#!/usr/bin/env python3
"""Verify the ticketing API, replica fan-out, payment worker, and QR Lambda."""

from __future__ import annotations

import argparse
import base64
import os
import sys
import threading
import time
from collections import defaultdict
from typing import Any

import requests
import socketio

CHECK_NAMES = (
    "JWT login and token verification",
    "Nginx round-robin booking REST reaches both replicas",
    "Two WebSocket clients connect to distinct notification replicas",
    "Seat reservation succeeds with an authenticated JWT",
    "Redis-backed fan-out delivers seat_update to both replicas",
    "Checkout is accepted asynchronously by RabbitMQ",
    "FaaS Lambda ticket QR is saved as a valid PNG",
    "Redis-backed fan-out delivers ticket_issued to both replicas",
)


class VerificationError(RuntimeError):
    """A verification prerequisite failed and later checks cannot continue."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.getenv("API_BASE_URL", "http://localhost:8080"),
        help="Nginx API Gateway base URL (default: %(default)s)",
    )
    parser.add_argument(
        "--startup-timeout",
        type=float,
        default=45,
        help="Seconds to wait for the API Gateway health endpoint",
    )
    parser.add_argument(
        "--payment-timeout",
        type=float,
        default=90,
        help="Seconds to wait for the payment worker and ticket event",
    )
    parser.add_argument(
        "--rest-probes",
        type=int,
        default=20,
        help="Authenticated booking requests used to observe both upstreams",
    )
    parser.add_argument(
        "--email",
        default=os.getenv("DEMO_EMAIL", "demo@soa.edu"),
        help="Login email (default: %(default)s)",
    )
    parser.add_argument(
        "--password",
        default=os.getenv("DEMO_PASSWORD", "Pass123!"),
        help="Login password (default: demo password)",
    )
    args = parser.parse_args()
    args.base_url = args.base_url.rstrip("/")
    if args.rest_probes < 2:
        parser.error("--rest-probes must be at least 2")
    if args.startup_timeout <= 0 or args.payment_timeout <= 0:
        parser.error("timeouts must be greater than zero")
    return args


def wait_for_gateway(session: requests.Session, base_url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        try:
            response = session.get(f"{base_url}/health", timeout=3)
            if response.status_code == 200:
                return
            last_error = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            last_error = str(exc)
        time.sleep(1)
    raise VerificationError(f"API Gateway did not become healthy: {last_error}")


def add_client(
    name: str,
    base_url: str,
    received: dict[str, dict[str, list[dict[str, Any]]]],
    event_lock: threading.Lock,
) -> tuple[socketio.Client, str]:
    client = socketio.Client(
        reconnection=False,
        logger=False,
        engineio_logger=False,
    )

    def save_event(event_name: str):
        def callback(payload: dict[str, Any]) -> None:
            with event_lock:
                received[name][event_name].append(payload)

        return callback

    client.on("seat_update", save_event("seat_update"))
    client.on("ticket_issued", save_event("ticket_issued"))
    client.connect(
        base_url,
        socketio_path="socket.io",
        transports=["websocket"],
        wait_timeout=12,
    )
    try:
        info = client.call("get_server_info", timeout=8)
    except Exception:
        client.disconnect()
        raise
    if not isinstance(info, dict) or not info.get("replica"):
        client.disconnect()
        raise VerificationError(f"{name} did not receive notification replica metadata")
    return client, str(info["replica"])


def matching_event(
    received: dict[str, dict[str, list[dict[str, Any]]]],
    event_lock: threading.Lock,
    client_name: str,
    event_name: str,
    event_id: str,
    seat_id: str,
    expected_status: str | None = None,
) -> bool:
    with event_lock:
        for event in received[client_name][event_name]:
            if event.get("event_id") != event_id or event.get("seat_id") != seat_id:
                continue
            if expected_status is None or event.get("status") == expected_status:
                return True
    return False


def wait_for(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.2)
    return predicate()


def main() -> int:
    args = parse_args()
    checks: dict[str, tuple[bool, str] | None] = {
        name: None for name in CHECK_NAMES
    }

    def record(name: str, passed: bool, detail: str) -> None:
        checks[name] = (passed, detail)
        label = "PASS" if passed else "FAIL"
        print(f"[{label}] {name}: {detail}", flush=True)

    session = requests.Session()
    clients: list[socketio.Client] = []
    received: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: {"seat_update": [], "ticket_issued": []}
    )
    event_lock = threading.Lock()
    token = ""
    booking_id = ""
    checkout_accepted = False
    failure_reason = "an earlier verification step failed"

    try:
        wait_for_gateway(session, args.base_url, args.startup_timeout)
        login = session.post(
            f"{args.base_url}/api/auth/login",
            json={"email": args.email, "password": args.password},
            timeout=10,
        )
        if login.status_code != 200:
            record(
                CHECK_NAMES[0],
                False,
                f"login returned HTTP {login.status_code}: {login.text[:200]}",
            )
            raise VerificationError("Authentication failed")
        login_body = login.json()
        token = login_body.get("access_token", "")
        if not token:
            record(CHECK_NAMES[0], False, "login response did not include access_token")
            raise VerificationError("Authentication response was incomplete")

        auth_headers = {"Authorization": f"Bearer {token}"}
        verify = session.get(
            f"{args.base_url}/api/auth/verify",
            headers=auth_headers,
            timeout=10,
        )
        verify_body = verify.json() if verify.ok else {}
        token_valid = verify.status_code == 200 and verify_body.get("valid") is True
        record(
            CHECK_NAMES[0],
            token_valid,
            f"login HTTP {login.status_code}, verify HTTP {verify.status_code}",
        )
        if not token_valid:
            raise VerificationError("Bearer token verification failed")

        upstreams: set[str] = set()
        for _ in range(args.rest_probes):
            response = session.get(
                f"{args.base_url}/api/bookings/my-tickets",
                headers=auth_headers,
                timeout=10,
            )
            if response.status_code != 200:
                raise VerificationError(
                    "Booking REST probe failed with "
                    f"HTTP {response.status_code}: {response.text[:200]}"
                )
            upstream = response.headers.get("X-Upstream-Server", "")
            upstreams.update(
                value.strip() for value in upstream.split(",") if value.strip()
            )
        balanced = len(upstreams) >= 2
        record(
            CHECK_NAMES[1],
            balanced,
            f"{len(upstreams)} distinct X-Upstream-Server value(s) across "
            f"{args.rest_probes} requests: {', '.join(sorted(upstreams)) or 'none'}",
        )

        replicas: dict[str, str] = {}
        for client_name in ("client-a", "client-b"):
            client, replica = add_client(
                client_name,
                args.base_url,
                received,
                event_lock,
            )
            clients.append(client)
            replicas[client_name] = replica
        distinct_replicas = len(set(replicas.values())) == 2
        record(
            CHECK_NAMES[2],
            distinct_replicas,
            "connected replicas: " + ", ".join(sorted(set(replicas.values()))),
        )

        events_response = session.get(
            f"{args.base_url}/api/catalog/events",
            timeout=10,
        )
        events_response.raise_for_status()
        selected_event = None
        selected_seat = None
        for event in events_response.json():
            seats_response = session.get(
                f"{args.base_url}/api/catalog/events/{event['id']}/seats",
                timeout=10,
            )
            seats_response.raise_for_status()
            available = [
                seat
                for seat in seats_response.json().get("seats", [])
                if seat.get("status") == "AVAILABLE"
            ]
            if available:
                selected_event = event
                selected_seat = available[0]
                break
        if selected_event is None or selected_seat is None:
            raise VerificationError("No AVAILABLE seat was found to verify")

        reservation = session.post(
            f"{args.base_url}/api/bookings/reserve",
            headers=auth_headers,
            json={"seat_id": selected_seat["id"]},
            timeout=15,
        )
        if reservation.status_code != 201:
            record(
                CHECK_NAMES[3],
                False,
                f"reserve returned HTTP {reservation.status_code}: "
                f"{reservation.text[:200]}",
            )
            raise VerificationError("Seat reservation failed")
        booking = reservation.json()
        booking_id = booking.get("booking_id", "")
        reserved = bool(booking_id and booking.get("seat_id") == selected_seat["id"])
        record(
            CHECK_NAMES[3],
            reserved,
            f"HTTP 201 for event {selected_event['id']}, seat "
            f"{booking.get('seat_number')}; upstream "
            f"{reservation.headers.get('X-Upstream-Server', 'not reported')}",
        )
        if not reserved:
            raise VerificationError("Reservation response did not include a booking")

        seat_events_received = wait_for(
            lambda: all(
                matching_event(
                    received,
                    event_lock,
                    client_name,
                    "seat_update",
                    selected_event["id"],
                    selected_seat["id"],
                    "LOCKED",
                )
                for client_name in ("client-a", "client-b")
            ),
            timeout=25,
        )
        seat_fanout = seat_events_received and distinct_replicas
        record(
            CHECK_NAMES[4],
            seat_fanout,
            "both clients on distinct notification replicas "
            + (
                "received the matching LOCKED update"
                if seat_fanout
                else "did not both receive the matching LOCKED update"
            ),
        )

        checkout = session.post(
            f"{args.base_url}/api/bookings/checkout",
            headers=auth_headers,
            json={"booking_id": booking_id},
            timeout=15,
        )
        if checkout.status_code != 202:
            record(
                CHECK_NAMES[5],
                False,
                f"checkout returned HTTP {checkout.status_code}: "
                f"{checkout.text[:200]}",
            )
            raise VerificationError("Checkout was not accepted")
        checkout_accepted = True
        checkout_queued = checkout.json().get("booking_id") == booking_id
        record(
            CHECK_NAMES[5],
            checkout_queued,
            f"HTTP 202 queued booking {booking_id}",
        )

        ticket_event_seen = wait_for(
            lambda: all(
                matching_event(
                    received,
                    event_lock,
                    client_name,
                    "ticket_issued",
                    selected_event["id"],
                    selected_seat["id"],
                )
                for client_name in ("client-a", "client-b")
            ),
            timeout=args.payment_timeout,
        )
        ticket_fanout = ticket_event_seen and distinct_replicas
        record(
            CHECK_NAMES[7],
            ticket_fanout,
            "both clients on distinct notification replicas "
            + (
                "received ticket_issued"
                if ticket_fanout
                else "did not both receive ticket_issued"
            ),
        )

        deadline = time.monotonic() + args.payment_timeout
        confirmed_ticket = None
        while time.monotonic() < deadline:
            tickets_response = session.get(
                f"{args.base_url}/api/bookings/my-tickets",
                headers=auth_headers,
                timeout=10,
            )
            if tickets_response.status_code == 200:
                confirmed_ticket = next(
                    (
                        ticket
                        for ticket in tickets_response.json()
                        if ticket.get("booking_id") == booking_id
                        and ticket.get("status") == "paid"
                        and ticket.get("qr_code")
                    ),
                    None,
                )
                if confirmed_ticket:
                    break
            time.sleep(1)

        valid_png = False
        if confirmed_ticket:
            try:
                qr_bytes = base64.b64decode(confirmed_ticket["qr_code"], validate=True)
                valid_png = qr_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            except (ValueError, TypeError):
                valid_png = False
        record(
            CHECK_NAMES[6],
            valid_png,
            f"{'paid ticket and PNG QR found' if valid_png else 'paid ticket with valid PNG QR not found'}"
            + (f" for booking {booking_id}" if booking_id else ""),
        )
    except Exception as exc:
        failure_reason = str(exc) or exc.__class__.__name__
        print(f"[INFO] Verification stopped: {failure_reason}", file=sys.stderr)
    finally:
        if booking_id and not checkout_accepted and token:
            try:
                cleanup = session.delete(
                    f"{args.base_url}/api/bookings/{booking_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=10,
                )
                if cleanup.status_code not in (200, 404):
                    print(
                        "[WARN] Could not release the unsubmitted test reservation: "
                        f"HTTP {cleanup.status_code} {cleanup.text[:200]}",
                        file=sys.stderr,
                    )
            except requests.RequestException as exc:
                print(f"[WARN] Reservation cleanup failed: {exc}", file=sys.stderr)
        for client in clients:
            if client.connected:
                client.disconnect()
        session.close()
        for name, result in checks.items():
            if result is None:
                checks[name] = (False, f"not completed: {failure_reason}")

    print("\nEnd-to-end verification summary")
    for name in CHECK_NAMES:
        result = checks[name]
        assert result is not None
        label = "PASS" if result[0] else "FAIL"
        print(f"[{label}] {name}: {result[1]}")

    success = all(result is not None and result[0] for result in checks.values())
    print(f"\nResult: {'PASS' if success else 'FAIL'}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
