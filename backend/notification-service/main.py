import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

import socketio
import redis.asyncio as redis
from aiokafka import AIOKafkaConsumer
from fastapi import FastAPI

from common.http import configure_cors
from common.retry import retry_async

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)
origins = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:5173,http://localhost:8080,http://localhost:5000,http://localhost:5001,http://localhost:5002",
    ).split(",")
    if origin.strip()
]
redis_manager = socketio.AsyncRedisManager(
    os.getenv("REDIS_URL", "redis://redis:6379/0"),
    channel="ticketing-socketio",
)
redis_client = redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))
sio = socketio.AsyncServer(
    async_mode="asgi",
    client_manager=redis_manager,
    cors_allowed_origins=origins,
)


@sio.event
async def connect(sid, environ, auth):
    logger.info("Socket.IO client connected: %s", sid)


@sio.on("get_server_info")
async def get_server_info(sid):
    return {"replica": os.getenv("SERVICE_INSTANCE", "notification-service")}


@sio.event
async def disconnect(sid, reason=None):
    logger.info("Socket.IO client disconnected: %s", sid)


async def consume_ticket_events(consumer: AIOKafkaConsumer):
    async for message in consumer:
        event = json.loads(message.value.decode("utf-8"))
        event_type = event.get("type")
        status_by_event = {
            "SeatLocked": "LOCKED",
            "SeatReleased": "AVAILABLE",
            "TicketPurchased": "SOLD",
            "ticket.booking_created": "LOCKED",
            "ticket.booking_cancelled": "AVAILABLE",
            "ticket.payment_completed": "SOLD",
        }
        seat_status = status_by_event.get(event_type)
        if seat_status is not None:
            public_seat_update = {
                key: event[key]
                for key in ("type", "event_id", "seat_id", "seat_number")
                if key in event
            }
            await sio.emit(
                "seat_update",
                {**public_seat_update, "status": seat_status},
            )
        if event_type in {"TicketPurchased", "ticket.payment_completed"}:
            public_event = {
                key: value
                for key, value in event.items()
                if key not in {"user_email", "user_id", "booking_id"}
            }
            await sio.emit(
                "ticket_issued",
                public_event,
            )


async def consume_inventory_updates():
    pubsub = redis_client.pubsub()
    await pubsub.subscribe("ticketing:inventory")
    try:
        async for message in pubsub.listen():
            if message["type"] != "message":
                continue
            inventory = json.loads(message["data"])
            await sio.emit(
                "inventory_update",
                inventory,
            )
    finally:
        await pubsub.aclose()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await retry_async(redis_client.ping, "Redis")
    consumer = AIOKafkaConsumer(
        "ticket-events",
        bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092").split(","),
        group_id=os.getenv("KAFKA_GROUP_ID", "ticket-notification-workers"),
        enable_auto_commit=True,
        auto_offset_reset="earliest",
    )
    await retry_async(consumer.start, "Kafka notification consumer")
    consumer_task = asyncio.create_task(consume_ticket_events(consumer))
    inventory_task = asyncio.create_task(consume_inventory_updates())
    try:
        yield
    finally:
        consumer_task.cancel()
        inventory_task.cancel()
        await asyncio.gather(consumer_task, inventory_task, return_exceptions=True)
        await consumer.stop()
        await redis_client.aclose()


api = FastAPI(title="Ticketing Notification Service", lifespan=lifespan)
configure_cors(api)


@api.get("/health")
async def health():
    return {"status": "ok", "service": "notification-service"}


@sio.event
async def subscribe(sid, data):
    event_id = data.get("event_id") if isinstance(data, dict) else None
    if not event_id:
        return {"ok": False, "error": "event_id is required"}
    await sio.enter_room(sid, f"event:{event_id}")
    return {"ok": True, "room": f"event:{event_id}"}


asgi_app = socketio.ASGIApp(sio, other_asgi_app=api)