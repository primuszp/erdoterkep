"""Private on-disk checkpoints for an unfinished map selection."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .models import BBox


def _key(*values: object) -> str:
    return sha256(json.dumps(values, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(data)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class Parts:
    """One namespace for a single source layer and its query parameters."""

    def __init__(self, path: Path):
        self.path = path
        self.reused = 0
        self.oldest_cached_at: str | None = None

    def _file(self, bounds: BBox) -> Path:
        return self.path / (_key(*map(float, bounds)) + ".part")

    def read(self, bounds: BBox) -> bytes | None:
        path = self._file(bounds)
        try:
            data = path.read_bytes()
            timestamp = path.stat().st_mtime
        except FileNotFoundError:
            return None
        payload = data[32:]
        if sha256(payload).digest() != data[:32]:
            return None
        stamp = datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")
        if not self.oldest_cached_at or stamp < self.oldest_cached_at:
            self.oldest_cached_at = stamp
        self.reused += 1
        return payload

    def save(self, bounds: BBox, payload: bytes) -> None:
        path = self._file(bounds)
        _write(path, sha256(payload).digest() + payload)

    def clear(self) -> None:
        if self.path.is_dir():
            shutil.rmtree(self.path)


class Checkpoint(Parts):
    """Output settings can change without invalidating the source tiles."""

    def __init__(self, root: Path, source: str, bbox: BBox):
        super().__init__(root / _key("v1", source) / _key(*map(float, bbox)))

    def layer(self, *params: object) -> Parts:
        return Parts(self.path / _key(*params))

    def remember(self, settings: dict) -> None:
        _write(self.path / "plan.json", json.dumps(settings, allow_nan=False).encode())

    @staticmethod
    def pending(root: Path, source: str) -> list[dict]:
        results = []
        for path in (root / _key("v1", source)).glob("*/plan.json"):
            try:
                settings = json.loads(path.read_bytes())
                if isinstance(settings, dict):
                    results.append({"plan": settings, "updated": path.stat().st_mtime})
            except (OSError, ValueError):
                continue
        return sorted(results, key=lambda entry: entry["updated"], reverse=True)
