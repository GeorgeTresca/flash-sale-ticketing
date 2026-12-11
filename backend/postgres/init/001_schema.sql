CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS events (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    venue TEXT NOT NULL,
    starts_at TIMESTAMPTZ NOT NULL,
    price NUMERIC(10, 2) NOT NULL CHECK (price >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS seats (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id UUID NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    seat_number INTEGER NOT NULL CHECK (seat_number > 0),
    status TEXT NOT NULL DEFAULT 'AVAILABLE'
        CHECK (status IN ('AVAILABLE', 'LOCKED', 'SOLD')),
    UNIQUE (event_id, seat_number)
);

ALTER TABLE users ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'user';

CREATE TABLE IF NOT EXISTS tickets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id),
    event_id UUID NOT NULL REFERENCES events(id),
    seat_id UUID NOT NULL REFERENCES seats(id),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'paid', 'cancelled')),
    qr_code TEXT,
    qr_signature TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (now() + interval '5 minutes'),
    paid_at TIMESTAMPTZ
);

ALTER TABLE tickets ADD COLUMN IF NOT EXISTS qr_signature TEXT;
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS tickets_seat_id_key;
ALTER TABLE seats DROP CONSTRAINT IF EXISTS seats_status_check;
UPDATE seats SET status = upper(status) WHERE status <> upper(status);
ALTER TABLE seats ALTER COLUMN status SET DEFAULT 'AVAILABLE';
ALTER TABLE seats ADD CONSTRAINT seats_status_check
    CHECK (status IN ('AVAILABLE', 'LOCKED', 'SOLD'));

CREATE INDEX IF NOT EXISTS idx_seats_event_status ON seats(event_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_user_created ON tickets(user_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_active_seat
    ON tickets(seat_id) WHERE status IN ('pending', 'paid');

INSERT INTO events (id, name, description, venue, starts_at, price) VALUES
    ('10000000-0000-4000-8000-000000000001', 'Summer Sound Festival', 'A full day of live music from emerging and established artists.', 'Central Park Arena', '2027-07-18 17:00:00+00', 79.00),
    ('10000000-0000-4000-8000-000000000002', 'Future Tech Summit', 'Talks and workshops on cloud, AI, and responsible technology.', 'Riverside Convention Center', '2027-05-22 09:00:00+00', 129.00),
    ('10000000-0000-4000-8000-000000000003', 'Jazz by the Bay', 'An intimate evening of contemporary and classic jazz.', 'Harborfront Hall', '2027-08-06 19:30:00+00', 55.00)
ON CONFLICT (id) DO NOTHING;

INSERT INTO seats (event_id, seat_number)
SELECT event_id, seat_number
FROM (
    VALUES
        ('10000000-0000-4000-8000-000000000001'::UUID),
        ('10000000-0000-4000-8000-000000000002'::UUID),
        ('10000000-0000-4000-8000-000000000003'::UUID)
) AS seeded_events(event_id)
CROSS JOIN generate_series(1, 20) AS seat_number
ON CONFLICT (event_id, seat_number) DO NOTHING;
