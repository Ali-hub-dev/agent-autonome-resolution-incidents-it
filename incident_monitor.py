"""Surveillance continue du serveur du laboratoire."""

import logging
from collections import deque
from datetime import datetime, timezone
from threading import Event, Lock, Thread

from incident_engine import SAMPLE_COUNT, THRESHOLD_MS


LOGGER = logging.getLogger(__name__)


class LatencyMonitor:
    def __init__(self, probe, on_alert, interval=1.0):
        self.probe = probe
        self.on_alert = on_alert
        self.interval = interval
        self._slow = deque(maxlen=SAMPLE_COUNT)
        self._latched = False
        self._stop = Event()
        self._lock = Lock()
        self._snapshot = {"status": "waiting", "last_sample": None, "checked_at": None, "last_incident_id": None}
        self._thread = Thread(target=self._run, name="latency-monitor", daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()

    def snapshot(self):
        with self._lock:
            return {**self._snapshot, "threshold_ms": THRESHOLD_MS, "required_samples": SAMPLE_COUNT}

    def _update(self, **fields):
        with self._lock:
            self._snapshot.update(fields)

    def check(self):
        sample = self.probe("/service")
        checked_at = datetime.now(timezone.utc).isoformat()
        if not sample["ok"]:
            self._slow.clear()
            self._update(status="unavailable", last_sample=sample, checked_at=checked_at)
            return
        if sample["ms"] <= THRESHOLD_MS:
            self._slow.clear()
            self._latched = False
            self._update(status="healthy", last_sample=sample, checked_at=checked_at)
            return

        self._slow.append(sample)
        if self._latched or len(self._slow) < SAMPLE_COUNT:
            self._update(status="slow", last_sample=sample, checked_at=checked_at)
            return

        self._latched = True
        self._update(status="responding", last_sample=sample, checked_at=checked_at)
        incident_id = self.on_alert(list(self._slow))
        self._update(status="checking_recovery", last_incident_id=str(incident_id))

    def _run(self):
        while not self._stop.is_set():
            try:
                self.check()
            except Exception:
                LOGGER.exception("Échec pendant la surveillance du service local")
                self._update(status="error")
            self._stop.wait(self.interval)
