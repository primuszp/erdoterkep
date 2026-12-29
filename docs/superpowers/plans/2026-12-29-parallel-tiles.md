# Parallel map downloads implementation plan

**Goal** — Download independent EOV tiles concurrently in the local GUI.
**Architecture** — One package coordinator leases up to four independent HTTP clients to tile workers. Each successful request saves its own checkpoint. The coordinator handles splitting, deterministic merging and PNG placement.
**Tech stack** — Python 3.10+ standard library futures, existing requests, Pillow and OpenLayers.
**Spec** — [Map downloader](../specs/2026-12-29-erdoterkep-gui-design.md) plus the requested parallel transfers.

## Constraints and review
Keep one active job. Limit concurrency even under repeated splitting. Stop dispatch on failure or cancellation, join existing requests before retry or cleanup, keep good replies, and preserve output order. Count overlapping time once.

- [x] Verify concurrent activity and elapsed time with a fake clock in tests/test_progress.py. Update progress.py and app.js to display every active rectangle.
- [x] Prove overlap with synchronized WFS and PNG responses in tests/test_area.py and tests/test_gui.py. Implement bounded scheduling in area.py, give the GUI independent sessions and retain the single-client path.
- [x] Exercise cancellation, retry, corrupt parts and out-of-order results. Run pytest, Ruff, mypy, JS syntax, package and browser checks. Document behavior and compare serial and parallel transfers on identical input.
