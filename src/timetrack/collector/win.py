"""Focused window on Windows, asked once a second."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from .focus import Focus

POLL = 1.0


async def events() -> AsyncIterator[Focus | None]:
    from ..windows import active
    while True:
        yield active()
        await asyncio.sleep(POLL)
