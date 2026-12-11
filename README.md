# Scaling Real-Time Server-Side Notifications with Redis Pub/Sub, WebSockets, and Nginx Load Balancing in a Microservice Architecture

This tutorial explains how the ticketing system sends seat and ticket updates to browser clients connected to multiple notification-service replicas. It covers the runnable stack, the boundary between durable business events and low-latency fan-out, and a repeatable verification that exercises the actual gateway, RabbitMQ, Kafka, Redis, WebSockets, and LocalStack Lambda.

## Overview and architecture

The browser is a React Module Federation application: a host shell on port 5000 loads the event and ticket remotes on ports 5001 and 5002. It calls the Nginx gateway on port 8080 for authentication, catalog, and bookings, and owns a Socket.IO connection for live status and notifications.

Nginx routes `/api/auth/` to auth-service, `/api/catalog/` to catalog-service, and `/api/bookings/` to two booking-service replicas. Booking REST uses Nginx's default round-robin policy. `/socket.io/` uses `least_conn` and WebSocket upgrade headers to distribute persistent connections across two notification-service replicas. The response header `X-Upstream-Server` exposes the chosen upstream for HTTP requests.

PostgreSQL is the source of truth for users, events, seats, and tickets. Redis provides expiring locks and two Pub/Sub paths: catalog inventory messages on `ticketing:inventory`, and the Socket.IO manager channel `ticketing-socketio`. RabbitMQ's durable `payment_tasks` queue decouples checkout from payment processing. Kafka's `ticket-events` topic carries lifecycle events. The payment worker confirms a ticket, invokes LocalStack's `generate-ticket-qr` Lambda, persists the signed Base64 PNG, and publishes `TicketPurchased`.

The architecture and full interaction sequences are also available in [docs/c4-architecture.mmd](./docs/c4-architecture.mmd) and [docs/sequence-diagrams.mmd](./docs/sequence-diagrams.mmd).

```mermaid
C4Container
title Ticketing System — Container Diagram

Person(attendee, "Attendee", "Uses the browser ticketing app.")
System_Boundary(ticketing, "Real-Time Ticketing System") {
  Container(nginx, "Nginx API Gateway", "Nginx 1.27", "Routes API calls; balances booking and WebSocket traffic.")
  Container(host, "Host Shell", "React / Vite", "Authentication, remote composition, shared Socket.IO connection.")
  Container(events, "Events MFE", "React / Vite", "Event list, seat map, reserve, checkout.")
  Container(tickets, "Tickets MFE", "React / Vite", "Confirmed ticket QR and live sales feed.")
  Container(auth, "Auth Service", "Python 3.13 / FastAPI", "Registration, login, JWT verification.")
  Container(catalog, "Catalog Service", "Python 3.13 / FastAPI", "Events and seat projection.")
  Container(booking, "Booking Service x2", "Python 3.13 / FastAPI", "JWT-secured reserve, checkout, tickets.")
  Container(worker, "Payment Worker", "Python 3.13 / aio-pika", "Consumes payment commands and confirms tickets.")
  Container(notifications, "Notification Service x2", "FastAPI / python-socketio", "Kafka and Redis consumers; WebSocket delivery.")
  ContainerDb(postgres, "PostgreSQL", "PostgreSQL 15", "Users, events, seats, tickets, QR payloads.")
  Container(redis, "Redis", "Redis 7", "Seat locks, inventory Pub/Sub, Socket.IO Redis manager.")
  Container(rabbit, "RabbitMQ", "RabbitMQ 3", "Durable payment_tasks queue.")
  Container(kafka, "Kafka", "Apache Kafka 3.7 / KRaft", "ticket-events lifecycle topic.")
  Container(localstack, "LocalStack Lambda", "LocalStack 3.4", "generate-ticket-qr FaaS function.")
}
Rel(attendee, host, "Loads UI", "HTTP :5000")
Rel(host, events, "Loads EventCatalog remote", "HTTP :5001")
Rel(host, tickets, "Loads MyTickets remote", "HTTP :5002")
Rel(host, nginx, "REST and Socket.IO", "HTTP / WebSocket :8080")
Rel(events, nginx, "Catalog and booking APIs")
Rel(tickets, nginx, "My tickets API")
Rel(nginx, auth, "Routes /api/auth/")
Rel(nginx, catalog, "Routes /api/catalog/")
Rel(nginx, booking, "Round-robin /api/bookings/")
Rel(nginx, notifications, "Least-connections /socket.io/")
Rel(auth, postgres, "Reads/writes users")
Rel(catalog, postgres, "Reads and projects seats")
Rel(catalog, kafka, "Consumes ticket-events")
Rel(catalog, redis, "Publishes inventory")
Rel(booking, postgres, "Persists reservations")
Rel(booking, redis, "Locks seats")
Rel(booking, kafka, "Publishes seat events")
Rel(booking, rabbit, "Queues payment commands")
Rel(worker, rabbit, "Consumes payment_tasks")
Rel(worker, postgres, "Confirms tickets")
Rel(worker, localstack, "Invokes QR Lambda")
Rel(worker, kafka, "Publishes TicketPurchased")
Rel(notifications, kafka, "Consumes ticket-events")
Rel(notifications, redis, "Socket.IO manager and inventory Pub/Sub")
Rel(notifications, host, "Pushes live events", "Socket.IO")
```

### Sequence flows

The first flow shows the JWT check, round-robin booking request, expiring seat lock, and event fan-out:

```mermaid
sequenceDiagram
    actor Attendee
    participant Browser
    participant Nginx
    participant Auth
    participant Booking
    participant Redis
    participant Postgres
    participant Kafka
    participant Notifications
    Attendee->>Browser: Submit credentials
    Browser->>Nginx: POST /api/auth/login
    Nginx->>Auth: Forward login
    Auth-->>Browser: HS256 JWT
    Browser->>Nginx: POST /api/bookings/reserve + Bearer JWT
    Nginx->>Booking: Round-robin to one replica
    Booking->>Booking: Validate JWT
    Booking->>Redis: Acquire seat lock with expiry
    Booking->>Postgres: Create pending booking
    Booking->>Kafka: Publish SeatLocked
    Kafka-->>Notifications: Consume lifecycle event
    Notifications-->>Browser: Socket.IO seat_update
    Booking-->>Browser: 201 booking_id
```

Checkout is accepted before payment completes. Redis-backed Socket.IO fan-out delivers events even when the Kafka consumer and browser connections are on different replicas:

```mermaid
sequenceDiagram
    actor Attendee
    participant Browser
    participant Booking
    participant RabbitMQ
    participant Worker
    participant Lambda as LocalStack Lambda
    participant Postgres
    participant Kafka
    participant Redis
    participant Notifications
    Attendee->>Browser: Click checkout
    Browser->>Booking: POST /checkout
    Booking->>RabbitMQ: Queue ProcessPaymentCommand
    Booking-->>Browser: 202 Accepted
    RabbitMQ-->>Worker: Deliver payment task
    Worker->>Lambda: Generate ticket QR
    Lambda-->>Worker: Base64 PNG and signature
    Worker->>Postgres: Persist confirmed ticket
    Worker->>Kafka: Publish TicketPurchased
    Kafka-->>Notifications: Consumer receives purchase
    Notifications->>Redis: AsyncRedisManager publish
    Redis-->>Notifications: Cross-replica delivery
    Notifications-->>Browser: ticket_issued
    Browser->>Booking: GET /my-tickets
    Booking-->>Browser: Confirmed ticket and QR
```

### Full system quickstart

Install Docker Compose v2, then use PowerShell from the repository root:

```powershell
Copy-Item .env.example .env
# Replace development secrets before sharing or exposing the stack.
docker compose up --build -d
docker compose ps
```

Wait for the databases, brokers, LocalStack, APIs, and gateway to become healthy. The one-shot `db-migrate` and `kafka-init` containers should exit successfully. Open `http://localhost:5000`; the demo account is `demo@soa.edu` / `Pass123!`. PostgreSQL seeds three events with twenty seats each when the data volume is first created.

The API gateway is `http://localhost:8080`. RabbitMQ management is at `http://localhost:15672`, and LocalStack is at `http://localhost:4566`. PostgreSQL, Redis, and Kafka are also published on ports 5432, 6379, and 9092. Compose volumes persist across restarts; remove only the project database volume when intentionally resetting disposable data.

## The horizontal WebSocket scaling problem

A WebSocket is a long-lived TCP connection. Once Nginx upgrades a request, that connection belongs to one notification-service process until it closes. If replica A consumes a Kafka event but a browser is attached to replica B, a normal in-process `emit()` on A cannot reach B's socket. Adding replicas without a shared fan-out mechanism therefore makes notification delivery depend on which process happened to receive the event.

There are two related but distinct concerns. First, the application event needs to cross process boundaries; this project uses `python-socketio`'s `AsyncRedisManager`, which publishes Socket.IO manager messages through Redis Pub/Sub. A notification emitted by one process is then delivered by the process holding each relevant socket. Second, Socket.IO may use Engine.IO HTTP long-polling before upgrading. Those polling requests carry a process-local session ID, so a load balancer must keep them on the same replica. Redis-backed event fan-out does not make polling sessions portable.

The host configures `transports: ['websocket']`, avoiding the multi-request polling session in this deployment. Nginx still uses an explicit upgrade map and long read timeouts. If polling fallback is enabled later, configure affinity (sticky sessions) and test the full handshake and polling lifecycle; do not assume the Redis manager replaces session affinity.

## Implementation walkthrough

The booking pool omits a balancing directive, which means Nginx uses round robin by default. The notification pool uses `least_conn` because WebSocket connections are long-lived and their active counts vary:

```nginx
upstream booking_service {
    zone booking_service 64k;
    server booking-service-1:8000 resolve;
    server booking-service-2:8000 resolve;
    keepalive 32;
}

upstream notification_service {
    zone notification_service 64k;
    least_conn;
    server notification-service-1:8000 resolve;
    server notification-service-2:8000 resolve;
    keepalive 16;
}
```

The gateway upgrades `/socket.io/` requests and identifies the selected upstream:

```nginx
location /socket.io/ {
    proxy_pass http://notification_service;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_set_header Host $host;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
    add_header X-Upstream-Server $upstream_addr always;
}
```

Each notification replica constructs the same Redis manager with a shared URL and channel:

```python
redis_manager = socketio.AsyncRedisManager(
    os.getenv("REDIS_URL", "redis://redis:6379/0"),
    channel="ticketing-socketio",
)
sio = socketio.AsyncServer(
    async_mode="asgi",
    client_manager=redis_manager,
    cors_allowed_origins=origins,
)
```

The notification service consumes `ticket-events`. For seat lifecycle events it emits a public `seat_update`; for purchases it removes account and booking identifiers before broadcasting `ticket_issued`:

```python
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
```

Separately, catalog-service projects Kafka seat changes into PostgreSQL and publishes `ticketing:inventory` on Redis. The notification service subscribes to that channel and emits `inventory_update`. This keeps durable lifecycle processing and fast inventory projection distinct from Socket.IO's cross-node manager channel.

## Verification and reproducible benchmark

Start the stack as above. If you have just edited Nginx on a running stack, validate and reload its mounted configuration with `docker compose exec nginx nginx -t` and `docker compose exec nginx nginx -s reload`. The booking REST benchmark logs in, makes repeated authenticated requests, and groups the Nginx upstream header:

```powershell
$login = Invoke-RestMethod -Method Post `
  -Uri http://localhost:8080/api/auth/login `
  -ContentType 'application/json' `
  -Body '{"email":"demo@soa.edu","password":"Pass123!"}'
$headers = @{ Authorization = "Bearer $($login.access_token)" }
$upstreams = 1..20 | ForEach-Object {
  (Invoke-WebRequest -Uri http://localhost:8080/api/bookings/my-tickets `
    -Headers $headers).Headers['X-Upstream-Server']
}
$upstreams | Group-Object | Select-Object Name, Count
```

There should be two distinct upstream addresses. `least_conn` makes no strict alternation promise for the WebSocket pool; the important check is that separate established clients land on different replicas and both receive the same event. Run the automated check for that fan-out and the full checkout path:

```powershell
python -m pip install -r scripts\requirements.txt
python scripts\verify_e2e.py
```

The script opens two WebSocket-only clients, asks each replica for its identity, reserves an available seat, and requires both clients to receive the matching `seat_update`. It then checks out, waits for `ticket_issued` on both connections, and polls the ticket API until it finds a paid ticket with valid Base64 PNG bytes. A successful run proves cross-replica Redis manager delivery as well as the RabbitMQ → payment worker → LocalStack Lambda → Kafka path. The script creates a real paid demo ticket and consumes a seat; use a disposable database when preserving showcase inventory matters.

For manual troubleshooting, `docker compose logs -f booking-service-1 booking-service-2 notification-service-1 notification-service-2` shows service activity. `docker compose exec redis redis-cli PUBSUB NUMSUB ticketing:inventory` reports inventory subscribers. The automated test is the stronger end-to-end proof because it checks actual client events on separately identified replicas rather than only Redis channel counts.

## Trade-offs and production pitfalls

Redis Pub/Sub is low latency and simple, but delivery is at-most-once: a subscriber disconnected during publication misses the message, and Redis does not retain it for replay. Use it here for live UI updates, not as the only record that a payment succeeded. Kafka retains `ticket-events` and tracks consumer offsets, allowing consumers to resume or replay within topic retention. This service currently enables Kafka auto-commit, so it does not claim exactly-once processing; a production consumer should commit after successful handling and make projections idempotent.

RabbitMQ separates checkout latency from payment duration. The booking API returns `202 Accepted` when the command is queued, not when a ticket is sold. The worker must tolerate redelivery, expired reservations, Lambda timeouts, and duplicate commands. Keep payment idempotency tied to the booking ID and monitor queue age as well as queue depth.

Round robin is appropriate for short booking requests; `least_conn` is a better fit for long-lived WebSockets, though neither is a health guarantee by itself. Use readiness checks, DNS-aware upstream resolution, graceful draining, and reconnect behavior when replicas change. If Socket.IO polling is re-enabled, add sticky sessions. If WebSocket-only transport remains, clients still need exponential reconnect/backoff and users need a clear disconnected state.

Finally, Redis is not a security boundary. Restrict its network access, protect broker credentials, rotate JWT and QR signing secrets, validate event schemas, and avoid broadcasting personal data. This implementation deliberately removes user and booking identifiers from global ticket notifications. Production deployments should add TLS, rate limits, structured metrics/tracing, secret management, retention policies, and alerting for Kafka lag, payment retries, and notification disconnects.

## Related documentation

- [C4 context, container, and component diagrams](./docs/c4-architecture.mmd)
- [Login/reservation and checkout sequence diagrams](./docs/sequence-diagrams.mmd)
