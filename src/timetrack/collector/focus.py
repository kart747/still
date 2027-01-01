"""What every desktop backend reports: the focused window."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Focus:
    app_id: str
    title: str
