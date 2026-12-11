import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from uuid import UUID

import redis.asyncio as redis
from aiokafka import AIOKafkaConsumer
from fastapi import FastAPI, HTTPException

from common.db import connect
from common.http import configure_cors
from common.retry import retry_async, retry_sync

logger = logging.getLogger(__name__)
redis_client = redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))


def wait_for_database():
    def check_database():
        with connect() as connection:
            connection.execute("SELECT 1")
        return True

    return retry_sync(check_database, "PostgreSQL")


async def apply_inventory_event(event: dict):
    event_type = event.get("type")
    seat_id = event.get("seat_id")
    if not seat_id:
        return
    status_by_event = {
        "SeatLocked": "LOCKED",
        "SeatReleased": "AVAILABLE",
        "TicketPurchased": "SOLD",
        "ticket.booking_created": "LOCKED",
        "ticket.booking_cancelled": "AVAILABLE",
        "ticket.payment_completed": "SOLD",
    }
    seat_status = status_by_event.get(event_type)
    if seat_status is None:
        return

    with connect() as connection:
        seat = connection.execute(
            """
            UPDATE seats SET status = %s
            WHERE id = %s
            RETURNING id, event_id, seat_number
            """,
            (seat_status, seat_id),
        ).fetchone()
        if seat is None:
            logger.warning("Inventory event references unknown seat %s", seat_id)
            return
        available_count = connection.execute(
            "SELECT count(*) FROM seats WHERE event_id = %s AND status = 'AVAILABLE'",
            (seat[1],),
        ).fetchone()[0]

    await redis_client.publish(
        "ticketing:inventory",
        json.dumps(
            {
                "event_id": str(seat[1]),
                "seat_id": str(seat[0]),
                "seat_number": seat[2],
                "status": seat_status,
                "available_seats": available_count,
            }
        ),
    )


async def consume_inventory(consumer: AIOKafkaConsumer):
    async for message in consumer:
        event = json.loads(message.value.decode("utf-8"))
        await apply_inventory_event(event)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await asyncio.to_thread(wait_for_database)
    await retry_async(redis_client.ping, "Redis")
    consumer = AIOKafkaConsumer(
        "ticket-events",
        bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(","),
        group_id="catalog-inventory",
        auto_offset_reset="earliest",
        enable_auto_commit=True,
    )
    await retry_async(consumer.start, "Kafka inventory consumer")
    consumer_task = asyncio.create_task(consume_inventory(consumer))
    try:
        yield
    finally:
        consumer_task.cancel()
        await asyncio.gather(consumer_task, return_exceptions=True)
        await consumer.stop()
        await redis_client.aclose()


app = FastAPI(title="Ticketing Catalog Service", lifespan=lifespan)
configure_cors(app)


@app.get("/health")
def health():
    with connect() as connection:
        connection.execute("SELECT 1")
    return {"status": "ok", "service": "catalog-service"}


@app.get("/events")
def list_events():
    with connect() as connection:
        events = connection.execute(
            """
            SELECT e.id, e.name, e.description, e.venue, e.starts_at, e.price,
                   COUNT(s.id) FILTER (WHERE s.status = 'AVAILABLE') AS available_seats
            FROM events e
            LEFT JOIN seats s ON s.event_id = e.id
            GROUP BY e.id
            ORDER BY e.starts_at
            """
        ).fetchall()
    return [
        {
            "id": str(row[0]),
            "name": row[1],
            "description": row[2],
            "venue": row[3],
            "starts_at": row[4],
            "price": row[5],
            "available_seats": row[6],
        }
        for row in events
    ]


@app.get("/events/{event_id}/seats")
def get_event_seats(event_id: UUID):
    with connect() as connection:
        event = connection.execute(
            "SELECT id FROM events WHERE id = %s",
            (event_id,),
        ).fetchone()
        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")
        seats = connection.execute(
            """
            SELECT id, seat_number, status FROM seats
            WHERE event_id = %s ORDER BY seat_number
            """,
            (event_id,),
        ).fetchall()
    return {
        "event_id": str(event[0]),
        "seats": [{"id": str(seat[0]), "seat_number": seat[1], "status": seat[2]} for seat in seats],
    }