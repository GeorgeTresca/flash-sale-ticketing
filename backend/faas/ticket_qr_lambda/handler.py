import base64
import hashlib
import hmac
import json
import os
import struct
import zlib

import qrcode


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    chunk = chunk_type + data
    return struct.pack(">I", len(data)) + chunk + struct.pack(
        ">I", zlib.crc32(chunk) & 0xFFFFFFFF
    )


def _qr_png(matrix: list[list[bool]], scale: int = 6) -> bytes:
    width = len(matrix) * scale
    scanlines = bytearray()
    for row in matrix:
        pixels = b"".join(
            (b"\x00" if is_dark else b"\xff") * scale for is_dark in row
        )
        for _ in range(scale):
            scanlines.append(0)
            scanlines.extend(pixels)
    header = struct.pack(">2I5B", width, width, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(bytes(scanlines)))
        + _png_chunk(b"IEND", b"")
    )


def handler(event, context):
    fields = ("ticket_id", "event_title", "seat_number", "user_email")
    if not isinstance(event, dict) or any(
        event.get(field) is None or event.get(field) == "" for field in fields
    ):
        return {"error": "ticket_id, event_title, seat_number, and user_email are required"}

    payload = {field: event[field] for field in fields}
    encoded_payload = json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(encoded_payload)
    qr.make(fit=True)
    image = _qr_png(qr.get_matrix())
    secret = os.getenv("QR_SIGNING_SECRET", "local-dev-signing-key").encode("utf-8")
    signature = hmac.new(secret, encoded_payload, hashlib.sha256).hexdigest()
    return {
        "qr_base64": base64.b64encode(image).decode("ascii"),
        "signature": signature,
    }
