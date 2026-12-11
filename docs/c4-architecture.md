# C4 Architecture

## Level 1 — System Context

```mermaid
C4Context
title Level 1 — Real-Time Ticketing System Context

Person(attendee, "Attendee", "Browses events, reserves seats, and presents a ticket QR code.")
Person(operator, "Showcase Operator", "Starts the stack and observes service and replica behavior.")
System(ticketing, "Real-Time Flash-Sale & Event Ticketing System", "A ticketing platform with asynchronous payment, QR issuance, and live inventory.")

Rel(attendee, ticketing, "Browses, reserves, and retrieves tickets", "HTTPS / WebSocket")
Rel(operator, ticketing, "Runs and verifies the local stack", "Docker Compose / HTTP")
```

## Level 2 — Container Diagram

```mermaid
C4Container
title Level 2 — Ticketing Containers

Person(attendee, "Attendee", "Uses the browser-based ticketing application.")

System_Boundary(ticketing, "Real-Time Ticketing System") {
  Container(gateway, "Nginx API Gateway", "Nginx 1.27", "Routes APIs, upgrades Socket.IO connections, and balances traffic across service replicas.")
  Container(host, "Host Shell", "React 19 / Vite 7", "Authenticates the attendee, composes remotes, and owns the shared Socket.IO connection.")
  Container(events_mfe, "Events Micro-Frontend", "React 19 / Vite 7", "Displays events and seat inventory; reserves and checks out seats.")
  Container(tickets_mfe, "Tickets Micro-Frontend", "React 19 / Vite 7", "Displays confirmed tickets, QR images, and live sales activity.")
  Container(auth, "Auth Service", "Python 3.13 / FastAPI", "Registers users, authenticates credentials, and verifies JWTs.")
  Container(catalog, "Catalog Service", "Python 3.13 / FastAPI", "Serves events and seats; projects Kafka events into PostgreSQL and Redis inventory updates.")
  Container(booking, "Booking Service (2 replicas)", "Python 3.13 / FastAPI", "Validates JWTs, acquires seat locks, publishes lifecycle events, and enqueues payments.")
  Container(payment, "Payment Worker", "Python 3.13 / aio-pika", "Consumes payment commands, confirms tickets, and publishes purchase events.")
  Container(notifications, "Notification Service (2 replicas)", "Python 3.13 / FastAPI + Socket.IO", "Consumes Kafka and Redis inventory messages; fans out Socket.IO events through Redis.")
  ContainerDb(postgres, "PostgreSQL", "PostgreSQL 15", "Stores users, events, seats, and tickets including QR data.")
  Container(redis, "Redis", "Redis 7", "Stores short-lived seat locks, inventory Pub/Sub, and the Socket.IO manager channel.")
  Container(rabbit, "RabbitMQ", "RabbitMQ 3", "Durable payment_tasks queue.")
  Container(kafka, "Kafka", "Apache Kafka 3.7 / KRaft", "ticket-events lifecycle topic.")
  Container(localstack, "LocalStack + QR Lambda", "LocalStack 3.4 / Python Lambda", "Hosts generate-ticket-qr, which returns a signed Base64 PNG.")
}

Rel(attendee, host, "Loads application", "HTTP :5000")
Rel(host, events_mfe, "Loads remoteEntry.js and EventCatalog", "HTTP :5001")
Rel(host, tickets_mfe, "Loads remoteEntry.js and MyTickets", "HTTP :5002")
Rel(host, gateway, "Authenticates and opens Socket.IO", "HTTP / WebSocket :8080")
Rel(events_mfe, gateway, "Reads catalog; reserves and checks out", "HTTP")
Rel(tickets_mfe, gateway, "Reads the attendee's tickets", "HTTP")
Rel(gateway, auth, "Routes /api/auth/")
Rel(gateway, catalog, "Routes /api/catalog/")
Rel(gateway, booking, "Round-robins /api/bookings/")
Rel(gateway, notifications, "Least-connections /socket.io/ with Upgrade")
Rel(auth, postgres, "Reads and writes users")
Rel(catalog, postgres, "Reads events and projects seat status")
Rel(catalog, kafka, "Consumes ticket-events")
Rel(catalog, redis, "Publishes ticketing:inventory")
Rel(booking, postgres, "Reads and updates bookings")
Rel(booking, redis, "Acquires and releases seat locks")
Rel(booking, kafka, "Publishes seat lifecycle events")
Rel(booking, rabbit, "Publishes ProcessPaymentCommand")
Rel(payment, rabbit, "Consumes payment_tasks")
Rel(payment, postgres, "Verifies and confirms tickets")
Rel(payment, localstack, "Invokes generate-ticket-qr")
Rel(payment, kafka, "Publishes TicketPurchased")
Rel(notifications, kafka, "Consumes ticket-events")
Rel(notifications, redis, "Uses AsyncRedisManager and subscribes to inventory Pub/Sub")
Rel(notifications, host, "Pushes live events to connected browsers", "Socket.IO")
```

## Level 3 — Booking and Payment Components

```mermaid
C4Component
title Level 3 — Booking Service and Payment Worker Components

Person(attendee, "Attendee", "Owns the authenticated booking.")
Container(gateway, "Nginx API Gateway", "Nginx", "Routes requests and balances booking replicas.")
ContainerDb(postgres, "PostgreSQL", "PostgreSQL 15", "Tickets, seats, events, and user records.")
Container(redis, "Redis", "Redis 7", "Atomic seat-lock keys with expiry.")
Container(rabbit, "RabbitMQ", "RabbitMQ 3", "Durable payment_tasks queue.")
Container(kafka, "Kafka", "Apache Kafka 3.7", "ticket-events topic.")
Container(localstack, "LocalStack Lambda", "Python Lambda", "generate-ticket-qr returns a PNG and signature.")

Container_Boundary(booking, "booking-service (2 replicas)") {
  Component(booking_routes, "Booking API", "FastAPI routes", "Reserve, checkout, ticket listing, and cancellation.")
  Component(jwt, "JWT dependency", "common.security", "Validates the HS256 bearer token and extracts the user ID.")
  Component(locking, "Seat lock coordinator", "Redis client", "Creates an NX/EX seat lock and releases it on cancellation.")
  Component(booking_store, "Booking repository", "Psycopg", "Persists the pending ticket and locked seat.")
  Component(lifecycle_producer, "Lifecycle producer", "KafkaProducer", "Publishes SeatLocked and SeatReleased.")
  Component(payment_publisher, "Payment publisher", "Pika", "Publishes ProcessPaymentCommand to payment_tasks.")
}
Container_Boundary(worker, "payment-worker") {
  Component(payment_consumer, "Payment consumer", "aio-pika", "Consumes and acknowledges payment_tasks messages.")
  Component(payment_verifier, "Payment processor", "Async Python", "Checks booking state and confirms valid pending payments.")
  Component(ticket_store, "Ticket repository", "Psycopg", "Stores paid status, QR Base64, and QR signature.")
  Component(qr_client, "QR Lambda client", "boto3", "Invokes LocalStack and verifies the returned signature and PNG.")
  Component(purchase_producer, "Purchase event producer", "AIOKafkaProducer", "Publishes TicketPurchased after confirmation.")
}

Rel(attendee, gateway, "Sends authorized booking requests", "HTTP + JWT")
Rel(gateway, booking_routes, "Routes /api/bookings/")
Rel(booking_routes, jwt, "Validates bearer token")
Rel(booking_routes, locking, "Acquires/releases seat lock")
Rel(booking_routes, booking_store, "Creates and reads booking")
Rel(booking_routes, lifecycle_producer, "Publishes reserve/cancel events")
Rel(booking_routes, payment_publisher, "Queues checkout command")
Rel(booking_store, postgres, "SQL")
Rel(locking, redis, "SET NX EX / compare-and-delete")
Rel(lifecycle_producer, kafka, "SeatLocked / SeatReleased")
Rel(payment_publisher, rabbit, "ProcessPaymentCommand")
Rel(payment_consumer, rabbit, "Consumes payment_tasks")
Rel(payment_consumer, payment_verifier, "Passes validated command")
Rel(payment_verifier, ticket_store, "Loads and confirms ticket")
Rel(ticket_store, postgres, "SQL transaction")
Rel(payment_verifier, qr_client, "Requests QR payload")
Rel(qr_client, localstack, "Lambda Invoke")
Rel(payment_verifier, purchase_producer, "Publishes confirmed purchase")
Rel(purchase_producer, kafka, "TicketPurchased")
```