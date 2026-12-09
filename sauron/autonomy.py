"""Bounded background queue runner for owner-controlled autonomy.

The runner never creates work by itself: it only executes missions already
queued by the owner or by an approved plan.  It is deliberately small, stops
cleanly, and records the last error without exposing secrets.
"""
from __future__ import annotations

import logging
import threading
import time

from .errors import ConflictError, SauronError
from .models import now_iso
from .redaction import redact

LOGGER = logging.getLogger("sauron.autonomy")


class AutoRunner:
    def __init__(
        self,
        service,
        interval_seconds: float,
        *,
        missions_per_cycle: int = 1,
        worker_id: str = "auto-runner",
    ):
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        if not 1 <= int(missions_per_cycle) <= 5:
            raise ValueError("missions_per_cycle must be between 1 and 5")
        if not worker_id or len(worker_id) > 64:
            raise ValueError("worker_id must be 1-64 characters")
        self._service = service
        self.interval_seconds = float(interval_seconds)
        self.missions_per_cycle = int(missions_per_cycle)
        self.worker_id = worker_id
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._runs = 0
        self._last_started_at: str | None = None
        self._last_finished_at: str | None = None
        self._last_error: str | None = None
        self._last_counts: dict | None = None

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="sauron-auto-runner", daemon=True
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        return thread is None or not thread.is_alive()

    def run_once(self) -> None:
        with self._lock:
            self._runs += 1
            self._last_started_at = now_iso()
        try:
            result = self._service.run_engine(
                worker_id=self.worker_id, cycles=self.missions_per_cycle
            )
            with self._lock:
                self._last_counts = result.get("counts")
                self._last_error = None
            LOGGER.info(
                "auto cycle completed worker=%s cycles=%s",
                self.worker_id,
                self.missions_per_cycle,
            )
        except ConflictError:
            with self._lock:
                self._last_error = "another engine run is active"
            LOGGER.info("auto cycle skipped: another engine run is active")
        except SauronError as exc:
            message = redact(str(exc))
            with self._lock:
                self._last_error = message
            LOGGER.warning("auto cycle failed: %s", message)
        except Exception as exc:  # noqa: BLE001 - background loop must stay alive
            message = redact(f"{exc.__class__.__name__}: {exc}")
            with self._lock:
                self._last_error = message
            LOGGER.exception("auto cycle crashed")
        finally:
            with self._lock:
                self._last_finished_at = now_iso()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.run_once()
            if self._stop.wait(self.interval_seconds):
                break

    def status(self) -> dict:
        with self._lock:
            thread = self._thread
            return {
                "running": bool(thread is not None and thread.is_alive()),
                "interval_seconds": self.interval_seconds,
                "missions_per_cycle": self.missions_per_cycle,
                "worker_id": self.worker_id,
                "runs": self._runs,
                "last_started_at": self._last_started_at,
                "last_finished_at": self._last_finished_at,
                "last_error": self._last_error,
                "last_counts": self._last_counts,
            }
