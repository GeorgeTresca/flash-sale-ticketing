import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")
logger = logging.getLogger(__name__)


def retry_sync(
    operation: Callable[[], T],
    description: str,
    attempts: int = 30,
    delay_seconds: float = 2,
) -> T:
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except Exception as exc:
            last_error = exc
            logger.warning(
                "%s is not ready (attempt %s/%s): %s",
                description,
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                time.sleep(delay_seconds)
    raise RuntimeError(f"{description} did not become ready") from last_error


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    description: str,
    attempts: int = 30,
    delay_seconds: float = 2,
) -> T:
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except Exception as exc:
            last_error = exc
            logger.warning(
                "%s is not ready (attempt %s/%s): %s",
                description,
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                await asyncio.sleep(delay_seconds)
    raise RuntimeError(f"{description} did not become ready") from last_error
