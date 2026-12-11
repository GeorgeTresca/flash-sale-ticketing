import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from threading import Event
from uuid import UUID

import aio_pika
import boto3
from aiokafka import AIOKafkaProducer
from fastapi import FastAPI, HTTPException

from common.db import connect
from common.http import configure_cors
from common.retry import retry_async, retry_sync

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)
consumer_ready = Event()
producer: AIOKafkaProducer | None = None


def load_ticket(booking_id: UUID):
    with connect() as connection:
        return connection.execute(
            """
            SELECT t.id, t.status, t.expires_at, t.event_id, t.seat_id,
                   e.name, s.seat_number, u.email, t.qr_code, t.qr_signature
            FROM tickets t
            JOIN events e ON e.id = t.event_id
            JOIN seats s ON s.id = t.seat_id
            JOIN users u ON u.id = t.user_id
            WHERE t.id = %s
            """,
            (booking_id,),
        ).fetchone()


def cancel_pending_ticket(booking_id: UUID, seat_id: UUID):
    with connect() as connection:
        with connection.transaction():
            cancelled = connection.execute(
                """
                UPDATE tickets SET status = 'cancelled'
                WHERE id = %s AND status = 'pending'
                RETURNING id
                """,
                (booking_id,),
            ).fetchone()
            if cancelled is None:
                return False
            connection.execute(
                "UPDATE seats SET status = 'AVAILABLE' WHERE id = %s AND status = 'LOCKED'",
                (seat_id,),
            )
            return True


def confirm_ticket(booking_id: UUID, seat_id: UUID, qr_base64: str, signature: str):
    with connect() as connection:
        with connection.transaction():
            ticket = connection.execute(
                """
                UPDATE tickets
                SET status = 'paid', paid_at = now(), qr_code = %s, qr_signature = %s
                WHERE id = %s AND status = 'pending' AND expires_at > now()
                RETURNING id
                """,
                (qr_base64, signature, booking_id),
            ).fetchone()
            if ticket is None:
                return False
            connection.execute(
                "UPDATE seats SET status = 'SOLD' WHERE id = %s AND status = 'LOCKED'",
                (seat_id,),
            )
            return True


def invoke_qr_lambda(event: dict) -> dict:
    client = boto3.client(
        "lambda",
        endpoint_url="http://localstack:4566",
        region_name=os.getenv("AWS_REGION", "us-east-1"),
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
    )
    response = client.invoke(
        FunctionName=os.getenv("QR_LAMBDA_NAME", "generate-ticket-qr"),
        InvocationType="RequestResponse",
        Payload=json.dumps(event).encode("utf-8"),
    )
    if response.get("FunctionError"):
        raise RuntimeError(response["Payload"].read().decode("utf-8"))
    result = json.loads(response["Payload"].read().decode("utf-8"))
    qr_base64 = result.get("qr_base64")
    signature = result.get("signature")
    if not isinstance(qr_base64, str) or not isinstance(signature, str):
        raise RuntimeError("QR Lambda returned an invalid response")
    payload = {
        field: event[field]
        for field in ("ticket_id", "event_title", "seat_number", "user_email")
    }
    encoded_payload = json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    expected_signature = hmac.new(
        os.environ["QR_SIGNING_SECRET"].encode("utf-8"),
        encoded_payload,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, expected_signature):
        raise RuntimeError("QR Lambda returned an invalid signature")
    try:
        image = base64.b64decode(qr_base64, validate=True)
    except ValueError as exc:
        raise RuntimeError("QR Lambda returned invalid Base64 image data") from exc
    if not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("QR Lambda response is not a PNG image")
    return result


async def publish_event(event: dict):
    if producer is None:
        raise RuntimeError("Kafka producer is not initialized")
    seat_id = event.get("seat_id")
    await producer.send_and_wait(
        "ticket-events",
        json.dumps(event, default=str).encode("utf-8"),
        key=str(seat_id).encode("utf-8") if seat_id else None,
    )


async def process_payment(message: dict):
    booking_id = UUID(message["booking_id"])
    ticket = await asyncio.to_thread(load_ticket, booking_id)
    if ticket is None:
        logger.warning("Payment request references missing booking %s", booking_id)
        return

    booking_uuid, ticket_status, expires_at, event_id, seat_id = ticket[:5]
    if ticket_status == "paid" and ticket[8] and ticket[9]:
        await publish_event(
            {
                "type": "TicketPurchased",
                "booking_id": str(booking_uuid),
                "event_id": str(event_id),
                "seat_id": str(seat_id),
                "seat_number": ticket[6],
                "event_title": ticket[5],
                "user_email": ticket[7],
            }
        )
        return
    if ticket_status != "pending":
        logger.info("Ignoring payment for %s booking %s", ticket_status, booking_id)
        return
    if expires_at <= datetime.now(timezone.utc):
        cancelled = await asyncio.to_thread(
            cancel_pending_ticket, booking_uuid, seat_id
        )
        if cancelled:
            await publish_event(
                {
                    "type": "SeatReleased",
                    "booking_id": str(booking_uuid),
                    "event_id": str(event_id),
                    "seat_id": str(seat_id),
                    "seat_number": ticket[6],
                    "status": "AVAILABLE",
                }
            )
        return

    await asyncio.sleep(0.25)
    if message.get("payment_valid") is False:
        logger.info("Payment verification failed for booking %s", booking_id)
        cancelled = await asyncio.to_thread(
            cancel_pending_ticket, booking_uuid, seat_id
        )
        if cancelled:
            await publish_event(
                {
                    "type": "SeatReleased",
                    "booking_id": str(booking_uuid),
                    "event_id": str(event_id),
                    "seat_id": str(seat_id),
                    "seat_number": ticket[6],
                    "status": "AVAILABLE",
                }
            )
        return

    qr_result = await asyncio.to_thread(
        invoke_qr_lambda,
        {
            "ticket_id": str(booking_uuid),
            "event_title": ticket[5],
            "seat_number": ticket[6],
            "user_email": ticket[7],
        },
    )
    confirmed = await asyncio.to_thread(
        confirm_ticket,
        booking_uuid,
        seat_id,
        qr_result["qr_base64"],
        qr_result["signature"],
    )
    if not confirmed:
        logger.warning("Booking %s expired before payment confirmation", booking_id)
        cancelled = await asyncio.to_thread(
            cancel_pending_ticket, booking_uuid, seat_id
        )
        if cancelled:
            await publish_event(
                {
                    "type": "SeatReleased",
                    "booking_id": str(booking_uuid),
                    "event_id": str(event_id),
                    "seat_id": str(seat_id),
                    "seat_number": ticket[6],
                    "status": "AVAILABLE",
                }
            )
        return
    await publish_event(
        {
            "type": "TicketPurchased",
            "booking_id": str(booking_uuid),
            "event_id": str(event_id),
            "seat_id": str(seat_id),
            "seat_number": ticket[6],
            "event_title": ticket[5],
            "user_email": ticket[7],
        }
    )


async def consume_payments():
    from urllib.parse import quote

    rabbit_user = quote(os.getenv("RABBITMQ_USER", "ticketing"), safe="")
    rabbit_password = quote(
        os.getenv("RABBITMQ_PASSWORD", "ticketing-dev-password"), safe=""
    )
    url = (
        f"amqp://{rabbit_user}:{rabbit_password}@"
        f"{os.getenv('RABBITMQ_HOST', 'rabbitmq')}/"
    )
    connection = await retry_async(
        lambda: aio_pika.connect_robust(url),
        "RabbitMQ connection",
    )
    async with connection:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=1)
        queue = await channel.declare_queue("payment_tasks", durable=True)
        consumer_ready.set()
        logger.info("Waiting for payment tasks")
        async with queue.iterator() as queue_iter:
            async for message in queue_iter:
                try:
                    command = json.loads(message.body)
                    if command.get("type") != "ProcessPaymentCommand":
                        raise ValueError("Unsupported payment command")
                except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                    logger.exception("Rejecting malformed payment command")
                    await message.reject(requeue=False)
                    continue
                try:
                    async with message.process(requeue=True):
                        await process_payment(command)
                except Exception:
                    logger.exception("Payment processing failed; request will be retried")


@asynccontextmanager
async def lifespan(_: FastAPI):
    global producer

    def check_database():
        with connect() as connection:
            connection.execute("SELECT 1")
        return True

    await asyncio.to_thread(retry_sync, check_database, "PostgreSQL")
    producer = await retry_async(
        lambda: _start_kafka_producer(),
        "Kafka producer",
    )
    consumer_task = asyncio.create_task(consume_payments())
    try:
        yield
    finally:
        consumer_task.cancel()
        await asyncio.gather(consumer_task, return_exceptions=True)
        consumer_ready.clear()
        if producer is not None:
            await producer.stop()


async def _start_kafka_producer():
    kafka_producer = AIOKafkaProducer(
        bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(",")
    )
    await kafka_producer.start()
    return kafka_producer


app = FastAPI(title="Ticketing Payment Worker", lifespan=lifespan)
configure_cors(app)


@app.get("/health")
def health():
    if not consumer_ready.is_set():
        raise HTTPException(status_code=503, detail="Payment consumer is not connected")
    return {"status": "ok", "service": "payment-worker"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        log_level=os.getenv("LOG_LEVEL", "info").lower(),
    )
