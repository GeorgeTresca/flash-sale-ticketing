# Sequence Diagrams

## Secured JWT Login and Load-Balanced Seat Reservation

```mermaid
sequenceDiagram
    autonumber
    actor Attendee
    participant Browser as Host Shell and Events MFE
    participant Nginx as Nginx API Gateway
    participant Auth as Auth Service
    participant Booking as Booking Service Replica
    participant Redis as Redis Seat Locks
    participant Postgres as PostgreSQL
    participant Kafka as Kafka ticket-events
    participant Catalog as Catalog Service
    participant Notifications as Notification Service
    participant Manager as Redis Socket.IO Pub/Sub

    Attendee->>Browser: Enter credentials
    Browser->>Nginx: POST /api/auth/login
    Nginx->>Auth: POST /login
    Auth->>Postgres: Find user and verify password hash
    Postgres-->>Auth: User and role
    Auth-->>Browser: HS256 JWT {sub, role}
    Browser->>Nginx: GET /api/auth/verify + Bearer JWT
    Nginx->>Auth: Verify bearer token
    Auth-->>Browser: valid, subject, role

    Attendee->>Browser: Select available seat
    Browser->>Nginx: POST /api/bookings/reserve + Bearer JWT
    Note over Nginx,Booking: Nginx uses round-robin for booking REST requests.
    Nginx->>Booking: Forward reserve request to selected replica
    Booking->>Booking: Validate JWT and extract user ID
    Booking->>Redis: SET seat-lock:{seat_id} token NX EX ttl
    Redis-->>Booking: Lock acquired
    Booking->>Postgres: Transaction: lock seat and create pending ticket
    Postgres-->>Booking: Booking ID, seat, expiry
    Booking->>Kafka: Publish SeatLocked
    Booking-->>Browser: 201 booking_id, seat_number

    par Kafka seat projection and direct live event
        Kafka-->>Catalog: Consume SeatLocked
        Catalog->>Postgres: Update seat status
        Catalog->>Redis: PUBLISH ticketing:inventory
        Redis-->>Notifications: Inventory Pub/Sub message
        Notifications->>Manager: Emit inventory_update
    and Socket.IO event fan-out
        Kafka-->>Notifications: Notification consumer reads SeatLocked
        Notifications->>Manager: Emit seat_update through AsyncRedisManager
        Manager-->>Notifications: Deliver to connected replicas
        Notifications-->>Browser: WebSocket seat_update / inventory_update
    end
```

## Asynchronous Checkout, QR Issuance, and WebSocket Delivery

```mermaid
sequenceDiagram
    autonumber
    actor Attendee
    participant MFE as Host Shell and Tickets MFE
    participant Nginx as Nginx API Gateway
    participant Booking as Booking Service
    participant Rabbit as RabbitMQ payment_tasks
    participant Worker as Payment Worker
    participant Postgres as PostgreSQL
    participant Lambda as LocalStack generate-ticket-qr
    participant Kafka as Kafka ticket-events
    participant Catalog as Catalog Service
    participant Inventory as Redis inventory Pub/Sub
    participant Notification as Notification Service Replica
    participant Manager as Redis Socket.IO Pub/Sub

    Attendee->>MFE: Click Checkout
    MFE->>Nginx: POST /api/bookings/checkout + Bearer JWT
    Nginx->>Booking: Forward to booking replica
    Booking->>Postgres: Confirm booking belongs to user and is pending
    Booking->>Rabbit: Publish ProcessPaymentCommand
    Booking-->>MFE: 202 Accepted {booking_id}

    Rabbit-->>Worker: Deliver durable payment task
    Worker->>Postgres: Load booking, event, seat, and user
    Worker->>Worker: Simulate payment verification
    Worker->>Lambda: Invoke with ticket ID, title, seat, email
    Lambda-->>Worker: qr_base64 and HMAC signature
    Worker->>Worker: Verify signature and PNG bytes
    Worker->>Postgres: Transaction: mark paid, save QR, mark seat SOLD
    Worker->>Kafka: Publish TicketPurchased

    par Ticket event fan-out across WebSocket replicas
        Kafka-->>Notification: Consume TicketPurchased
        Notification->>Manager: Emit ticket_issued via AsyncRedisManager
        Manager-->>Notification: Redis Pub/Sub reaches other replica
        Notification-->>MFE: WebSocket ticket_issued
    and Inventory projection
        Kafka-->>Catalog: Consume TicketPurchased
        Catalog->>Postgres: Project seat as SOLD
        Catalog->>Inventory: PUBLISH ticketing:inventory
        Inventory-->>Notification: inventory_update
        Notification->>Manager: Emit inventory_update
        Manager-->>MFE: WebSocket inventory_update
    end

    MFE->>Nginx: GET /api/bookings/my-tickets + Bearer JWT
    Nginx->>Booking: Fetch attendee tickets
    Booking->>Postgres: Read confirmed ticket and QR data
    Booking-->>MFE: Paid ticket with Base64 PNG QR
```