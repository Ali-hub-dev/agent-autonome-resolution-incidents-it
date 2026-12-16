import unittest
from unittest.mock import Mock

from incident_monitor import LatencyMonitor


SLOW = {"ok": True, "ms": 550}
HEALTHY = {"ok": True, "ms": 30}
UNAVAILABLE = {"ok": False, "error": "TimeoutError"}


class LatencyMonitorTests(unittest.TestCase):
    def test_raises_one_alert_per_episode_and_rearms_after_recovery(self):
        alert = Mock(return_value="incident-id")
        probe = Mock(side_effect=[SLOW] * 5 + [HEALTHY] + [SLOW] * 3)
        monitor = LatencyMonitor(probe, alert)

        for _ in range(2):
            monitor.check()
        alert.assert_not_called()

        for _ in range(3):
            monitor.check()
        alert.assert_called_once_with([SLOW] * 3)
        self.assertEqual(monitor.snapshot()["last_incident_id"], "incident-id")

        monitor.check()
        self.assertEqual(monitor.snapshot()["status"], "healthy")
        for _ in range(3):
            monitor.check()
        self.assertEqual(alert.call_count, 2)

    def test_http_error_interrupts_slow_sample_streak(self):
        alert = Mock()
        monitor = LatencyMonitor(Mock(side_effect=[SLOW, UNAVAILABLE, SLOW, SLOW]), alert)
        for _ in range(4):
            monitor.check()
        alert.assert_not_called()
