"""Live EOV tile coverage for one GIS package."""

from __future__ import annotations

from math import ceil
from threading import Lock
from time import monotonic

from .models import BBox


def _area(bounds: BBox) -> float:
    return (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])


class DownloadProgress:
    """Each requested source has equal weight. Only finished leaves cover area."""

    def __init__(self, bbox: BBox, total: int):
        self._lock = Lock()
        self._area = _area(bbox)
        self._total = total
        self._source = 0
        self._title = ""
        self._active: dict[BBox, None] = {}
        self._tiles: list[BBox] = []
        self._seen: set[BBox] = set()
        self._coverage = 0.0
        self._fresh = 0.0
        self._seconds = 0.0
        self._started = 0.0

    def begin(self, source: int, title: str) -> DownloadProgress | None:
        with self._lock:
            # Automatic retries replay earlier layers before reaching the failed tile.
            if source < self._source or (source == self._source and self._coverage >= 1 - 1e-9):
                return None
            if source != self._source:
                self._source = source
                self._title = title
                self._tiles.clear()
                self._seen.clear()
                self._coverage = 0.0
            self._active.clear()
        return self

    def start(self, bounds: BBox) -> None:
        with self._lock:
            if not self._active:
                self._started = monotonic()
            self._active[bounds] = None

    def fail(self, bounds: BBox) -> None:
        with self._lock:
            self._active.pop(bounds, None)

    def pause(self) -> None:
        with self._lock:
            self._active.clear()

    def complete(self, bounds: BBox, *, cached: bool = False, split: bool = False) -> None:
        with self._lock:
            if bounds in self._active:
                # A shared clock counts overlapping transfers only once.
                now = monotonic()
                self._seconds += now - self._started
                self._started = now
                del self._active[bounds]
            if split or bounds in self._seen:
                return
            self._seen.add(bounds)
            self._tiles.append(bounds)
            share = _area(bounds) / self._area
            self._coverage += share
            if not cached:
                self._fresh += share

    def snapshot(self, source: int = 0, after: int = 0, *, ready: bool = False) -> dict:
        """Return just the new rectangles when the browser already has the rest."""
        with self._lock:
            if source != self._source or not 0 <= after <= len(self._tiles):
                after = 0
            covered = max(0, self._source - 1 + min(1, self._coverage))
            remaining = self._total - covered
            eta = None
            if self._fresh and remaining > 1e-9:
                eta = max(1, ceil(self._seconds * remaining / self._fresh))
            return {
                "source": self._source,
                "total": self._total,
                "title": self._title,
                "after": after,
                "completed": self._tiles[after:],
                "active": next(iter(self._active), None),
                "active_tiles": list(self._active),
                "percent": 100 if ready else min(99, int(100 * covered / self._total)),
                "eta_seconds": 0 if ready else eta,
            }
