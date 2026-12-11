import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from uuid import UUID

import pika
import redis
from fastapi import Depends, FastAPI, HTTPException, status
from kafka import KafkaProducer
from pydantic import BaseModel
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from common.db import connect
from common.http import configure_cors
from common.retry import retry_sync
from common.security import get_current_user

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)
redis_client = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))
producer: KafkaProducer | None = None


class ReserveRequest(BaseModel):
    seat_id: UUID


class CheckoutRequest(BaseModel):
    booking_id: UUID


def create_kafka_producer():
    return KafkaProducer(
        bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(","),
        value_serializer=lambda value: json.dumps(value, default=str).encode("utf-8"),
        acks="all",
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    global producer

    def check_database():
        with connect() as connection:
            connection.execute("SELECT 1")
        return True

    retry_sync(check_database, "PostgreSQL")
    retry_sync(redis_client.ping, "Redis")
    producer = retry_sync(create_kafka_producer, "Kafka producer")
    yield
    if producer is not None:
        producer.close(timeout=5)


app = FastAPI(title="Ticketing Booking Service", lifespan=lifespan)
configure_cors(app)


def publish_event(event: dict):
    if producer is None:
        raise RuntimeError("Kafka producer has not been initialized")
    key = event.get("seat_id")
    producer.send(
        "ticket-events",
        event,
        key=str(key).encode("utf-8") if key else None,
    ).get(timeout=8)


def publish_payment_request(message: dict):
    credentials = pika.PlainCredentials(
        os.getenv("RABBITMQ_USER", "ticketing"),
        os.getenv("RABBITMQ_PASSWORD", "ticketing-dev-password"),
    )
    parameters = pika.ConnectionParameters(
        host=os.getenv("RABBITMQ_HOST", "rabbitmq"),
        credentials=credentials,
        heartbeat=30,
        blocked_connection_timeout=10,
        socket_timeout=5,
    )
    connection = pika.BlockingConnection(parameters)
    try:
        channel = connection.channel()
        channel.queue_declare(queue="payment_tasks", durable=True)
        channel.basic_publish(
            exchange="",
            routing_key="payment_tasks",
            body=json.dumps(message),
            properties=pika.BasicProperties(
                delivery_mode=pika.DeliveryMode.Persistent,
                content_type="application/json",
            ),
        )
    finally:
        connection.close()


def remove_seat_lock(seat_id: UUID, booking_id: UUID | None = None):
    lock_key = f"seat-lock:{seat_id}"
    if booking_id is None:
        redis_client.delete(lock_key)
    else:
        redis_client.eval(
            """
            if redis.call('GET', KEYS[1]) == ARGV[1] then
                return redis.call('DEL', KEYS[1])
            end
            return 0
            """,
            1,
            lock_key,
            str(booking_id),
        )


@app.get("/health")
def health():
    with connect() as connection:
        connection.execute("SELECT 1")
    redis_client.ping()
    if producer is None:
        raise HTTPException(status_code=503, detail="Kafka producer is unavailable")
    return {"status": "ok", "service": "booking-service"}


@app.post("/bookings/reserve", status_code=status.HTTP_201_CREATED)
@app.post("/bookings/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
@app.post("/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
def reserve_seat(
    payload: ReserveRequest,
    user_id: UUID = Depends(get_current_user),
):
    ttl = int(os.getenv("SEAT_LOCK_TTL_SECONDS", "300"))
    lock_key = f"seat-lock:{payload.seat_id}"
    lock_token = secrets.token_urlsafe(24)
    if not redis_client.set(lock_key, lock_token, nx=True, ex=ttl):
        raise HTTPException(status_code=409, detail="Seat is currently reserved")

    try:
        with connect() as connection:
            with connection.transaction():
                connection.execute(
                    """
                    UPDATE tickets SET status = 'cancelled'
                    WHERE seat_id = %s AND status = 'pending' AND expires_at <= now()
                    """,
                    (payload.seat_id,),
                )
                connection.execute(
                    """
                    UPDATE seats SET status = 'AVAILABLE'
                    WHERE id = %s AND status = 'LOCKED'
                      AND NOT EXISTS (
                          SELECT 1 FROM tickets
                          WHERE seat_id = %s AND status IN ('pending', 'paid')
                      )
                    """,
                    (payload.seat_id, payload.seat_id),
                )
                seat = connection.execute(
                    """
                    UPDATE seats SET status = 'LOCKED'
                    WHERE id = %s AND status = 'AVAILABLE'
                    RETURNING id, event_id, seat_number
                    """,
                    (payload.seat_id,),
                ).fetchone()
                if seat is None:
                    raise HTTPException(status_code=409, detail="Seat is not available")
                ticket = connection.execute(
                    """
                    INSERT INTO tickets (user_id, event_id, seat_id, expires_at)
                    VALUES (%s, %s, %s, now() + (%s * interval '1 second'))
                    RETURNING id, status, created_at, expires_at
                    """,
                    (user_id, seat[1], seat[0], ttl),
                ).fetchone()
        redis_client.set(lock_key, str(ticket[0]), ex=ttl)
    except (ForeignKeyViolation, UniqueViolation) as exc:
        redis_client.delete(lock_key)
        raise HTTPException(status_code=404, detail="Seat or user not found") from exc
    except Exception:
        redis_client.delete(lock_key)
        raise

    event = {
        "type": "SeatLocked",
        "booking_id": str(ticket[0]),
        "user_id": str(user_id),
        "event_id": str(seat[1]),
        "seat_id": str(seat[0]),
        "seat_number": seat[2],
        "status": "LOCKED",
    }
    try:
        publish_event(event)
    except Exception as exc:
        logger.exception("Could not publish seat lock event for booking %s", ticket[0])
        with connect() as connection:
            with connection.transaction():
                connection.execute(
                    "UPDATE tickets SET status = 'cancelled' WHERE id = %s AND status = 'pending'",
                    (ticket[0],),
                )
                connection.execute(
                    "UPDATE seats SET status = 'AVAILABLE' WHERE id = %s AND status = 'LOCKED'",
                    (seat[0],),
                )
        remove_seat_lock(seat[0], ticket[0])
        raise HTTPException(status_code=503, detail="Inventory service is unavailable") from exc

    return {
        "booking_id": str(ticket[0]),
        "event_id": str(seat[1]),
        "seat_id": str(seat[0]),
        "seat_number": seat[2],
        "status": ticket[1],
        "expires_at": ticket[3],
    }


@app.post("/bookings/checkout", status_code=status.HTTP_202_ACCEPTED)
def checkout(
    payload: CheckoutRequest,
    user_id: UUID = Depends(get_current_user),
):
    with connect() as connection:
        booking = connection.execute(
            """
            SELECT t.id, t.event_id, t.seat_id
            FROM tickets t
            WHERE t.id = %s AND t.user_id = %s
              AND t.status = 'pending' AND t.expires_at > now()
            """,
            (payload.booking_id, user_id),
        ).fetchone()
        if booking is None:
            raise HTTPException(
                status_code=404,
                detail="Pending booking not found or reservation has expired",
            )

    command = {
        "type": "ProcessPaymentCommand",
        "booking_id": str(booking[0]),
        "user_id": str(user_id),
        "event_id": str(booking[1]),
        "seat_id": str(booking[2]),
    }
    try:
        publish_payment_request(command)
    except Exception as exc:
        logger.exception("Could not enqueue payment for booking %s", booking[0])
        raise HTTPException(status_code=503, detail="Payment service is unavailable") from exc
    return {"booking_id": str(booking[0]), "status": "payment_processing"}


@app.get("/bookings/my-tickets")
@app.get("/bookings/tickets", include_in_schema=False)
@app.get("/tickets", include_in_schema=False)
def list_my_tickets(user_id: UUID = Depends(get_current_user)):
    with connect() as connection:
        tickets = connection.execute(
            """
            SELECT t.id, t.event_id, t.seat_id, s.seat_number, e.name,
                   t.status, t.qr_code, t.qr_signature, t.created_at, t.expires_at
            FROM tickets t
            JOIN events e ON e.id = t.event_id
            JOIN seats s ON s.id = t.seat_id
            WHERE t.user_id = %s
            ORDER BY t.created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [
        {
            "booking_id": str(row[0]),
            "event_id": str(row[1]),
            "seat_id": str(row[2]),
            "seat_number": row[3],
            "event_title": row[4],
            "status": row[5],
            "qr_code": row[6],
            "qr_signature": row[7],
            "created_at": row[8],
            "expires_at": row[9],
        }
        for row in tickets
    ]


@app.delete("/{ticket_id}")
@app.delete("/bookings/{ticket_id}", include_in_schema=False)
def cancel_ticket(ticket_id: UUID, user_id: UUID = Depends(get_current_user)):
    with connect() as connection:
        with connection.transaction():
            ticket = connection.execute(
                """
                UPDATE tickets SET status = 'cancelled'
                WHERE id = %s AND user_id = %s AND status = 'pending'
                  AND expires_at > now()
                RETURNING seat_id
                """,
                (ticket_id, user_id),
            ).fetchone()
            if ticket is None:
                raise HTTPException(
                    status_code=404,
                    detail="Pending ticket not found or reservation has expired",
                )
            connection.execute(
                "UPDATE seats SET status = 'AVAILABLE' WHERE id = %s AND status = 'LOCKED'",
                (ticket[0],),
            )
    remove_seat_lock(ticket[0], ticket_id)
    with connect() as connection:
        seat = connection.execute(
            "SELECT event_id, seat_number FROM seats WHERE id = %s",
            (ticket[0],),
        ).fetchone()
    publish_event(
        {
            "type": "SeatReleased",
            "booking_id": str(ticket_id),
            "event_id": str(seat[0]),
            "seat_id": str(ticket[0]),
            "seat_number": seat[1],
            "status": "AVAILABLE",
        }
    )
    return {"booking_id": str(ticket_id), "status": "cancelled"}
