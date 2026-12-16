import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from incident_engine import (
    IncidentMemory, TelemetryFinding, corroborate_with_logs, diagnose_telemetry, run_incident, summarize_log_activity,
)
from incident_lab import LabState, load_agent, probe, serve_lab
from http.client import HTTPConnection
import json

CPU_CAUSE = "currencyservice:cpu"
STOP_CPU = "stop_cpu_stressor"


class IncidentEngineTests(unittest.TestCase):
    """Le coordinateur du laboratoire, avec le vrai modèle entraîné et des temps de réponse contrôlés."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory_path = Path(folder.name) / "test.sqlite3"
        self.memory = IncidentMemory(self.memory_path)

    def run_case(self, scenario, incident_id="test-incident", probe=None, state=None, allow_remediation=True):
        state = state if state is not None else LabState(scenario)

        def simulated_probe(path):
            return {"ok": True, "ms": 5 if path == "/live" else state.response_delay() * 1000}

        events = []

        def report(event, message, **details):
            events.append({"event": event, **details})

        result = run_incident(incident_id, state, probe or simulated_probe, self.memory, report,
                              agent=load_agent(), allow_remediation=allow_remediation)
        self.assertEqual(result, 0 if events[-1]["event"] in ("healthy", "resolved") else 2)
        return events

    def test_healthy_server_does_not_trigger_diagnosis_or_action(self):
        events = self.run_case("healthy")
        self.assertEqual([event["event"] for event in events], ["monitoring", "healthy"])

    def test_trained_model_finds_the_backup_and_resolution_is_reused(self):
        initial = self.run_case("slow", "first")
        self.assertEqual([event["event"] for event in initial],
                         ["monitoring", "diagnosis", "plan", "action", "verification", "resolved"])
        leader = initial[1]["hypotheses"][0]
        self.assertEqual((leader["service"], leader["fault"]), ("currencyservice", "cpu"))
        self.assertTrue(initial[4]["http_ok"] and initial[4]["metrics_ok"])
        later = self.run_case("slow", "second")
        plan = next(event for event in later if event["event"] == "plan")
        self.assertEqual(plan["similar_incidents"], [{"incident_id": "first", "action": STOP_CPU}])

    def test_low_confidence_or_security_signal_blocks_any_action(self):
        for scenario, reason in (("unknown", "low_confidence"), ("security", "security_signal")):
            with self.subTest(scenario=scenario):
                events = self.run_case(scenario)
                self.assertEqual(events[-1]["reason"], reason)
                self.assertFalse(any(event["event"] in ("plan", "action") for event in events))
        self.assertEqual(self.memory.similar_resolutions(CPU_CAUSE), [])

    def test_approval_is_required_before_acting(self):
        events = self.run_case("slow", allow_remediation=False)
        self.assertEqual(events[-1]["reason"], "approval_required")
        self.assertNotIn("action", [event["event"] for event in events])

    def test_persistent_slowness_fails_verification_and_escalates(self):
        events = self.run_case("persistent")
        diagnoses = [event for event in events if event["event"] == "diagnosis"]
        self.assertEqual([event["attempt"] for event in diagnoses], [1, 2])
        # Les métriques sont revenues à la normale, mais le serveur reste lent : seconde cause.
        self.assertTrue(diagnoses[-1]["metrics_ok"])
        self.assertFalse(diagnoses[-1]["http_ok"])
        self.assertEqual([event["event"] for event in events].count("action"), 1)
        self.assertEqual(events[-1]["reason"], "verification_failed")
        self.assertEqual(self.memory.similar_resolutions(CPU_CAUSE), [])

    def test_wrong_diagnosis_is_caught_by_verification(self):
        events = self.run_case("disk")
        plan = next(event for event in events if event["event"] == "plan")
        self.assertEqual((plan["service"], plan["fault"]), ("productcatalogservice", "mem"))
        verification = next(event for event in events if event["event"] == "verification")
        self.assertFalse(verification["http_ok"] or verification["metrics_ok"])
        self.assertEqual(events[-1]["reason"], "verification_failed")

    def test_http_error_is_escalated_without_action(self):
        events = self.run_case("slow", probe=lambda path: {"ok": False, "error": "TimeoutError"})
        self.assertEqual([event["event"] for event in events], ["monitoring", "escalated"])
        self.assertEqual(events[-1]["reason"], "unconfirmed_slowdown")

    def test_scheduled_backup_turns_a_healthy_lab_into_an_incident(self):
        state = LabState("healthy")
        self.assertEqual(state.response_delay(), 0.03)
        self.assertEqual(state.inspect_system(), {"background_jobs": []})
        state.start_backup()
        self.assertEqual(state.response_delay(), 0.55)
        self.assertEqual(state.inspect_system(), {"background_jobs": ["sauvegarde compressée"]})
        self.assertEqual(self.run_case("slow", state=state)[-1]["event"], "resolved")
        self.assertEqual(state.response_delay(), 0.03)


class ShopPageTests(unittest.TestCase):
    """La page de la mini-boutique et son bouton de panne."""

    def request(self, port, method, path):
        connection = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_page_status_and_fault_button(self):
        state = LabState("healthy")
        with serve_lab(state) as port:
            status, page = self.request(port, "GET", "/")
            self.assertEqual(status, 200)
            self.assertIn("Mini-boutique".encode(), page)
            status, body = self.request(port, "GET", "/status.json")
            shop = json.loads(body)
            self.assertEqual((status, shop["background_jobs"], len(shop["services"])), (200, [], 12))
            self.assertLess(probe(port, "/service")["ms"], 250)

            status, body = self.request(port, "POST", "/panne")
            self.assertEqual((status, json.loads(body)), (200, {"started": True}))
            self.assertGreater(probe(port, "/service")["ms"], 250)
            currency = next(item for item in json.loads(self.request(port, "GET", "/status.json")[1])["services"]
                            if item["service"] == "currencyservice")
            self.assertGreater(currency["cpu"], 30)
            # Une seconde panne pendant la première est refusée.
            self.assertEqual(self.request(port, "POST", "/panne")[0], 409)
            self.assertEqual(self.request(port, "POST", "/autre")[0], 404)

    def test_fault_can_be_triggered_again_after_repair(self):
        state = LabState("healthy")
        state.start_backup()
        events = []
        run_incident("x", state, lambda path: {"ok": True, "ms": 5 if path == "/live" else state.response_delay() * 1000},
                     IncidentMemory(Path(self.enterContext(TemporaryDirectory())) / "m.sqlite3"),
                     lambda event, message, **details: events.append(event), agent=load_agent())
        self.assertEqual(events[-1], "resolved")
        self.assertTrue(state.start_backup())
        self.assertEqual(state.response_delay(), 0.55)


class TelemetryDiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.timestamps = list(range(0, 600, 60))

    def test_detects_cpu_increase_and_prioritizes_it_over_latency(self):
        metrics = {
            "checkout_cpu": [1.0] * 5 + [3.0] * 5,
            "frontend_latency-90": [1.0] * 5 + [9.0] * 5,
        }
        findings = diagnose_telemetry(self.timestamps, metrics, alert_time=300)
        self.assertEqual([(item.service, item.fault) for item in findings],
                         [("checkout", "cpu"), ("frontend", "delay")])

    def test_can_report_latency_when_resources_are_stable(self):
        metrics = {"catalog_latency-90": [100] * 5 + [200] * 5, "catalog_cpu": [1.0] * 10}
        findings = diagnose_telemetry(self.timestamps, metrics, alert_time=300)
        self.assertEqual([(item.service, item.fault) for item in findings], [("catalog", "delay")])

    def test_abstains_when_metrics_are_stable_or_missing(self):
        metrics = {"frontend_cpu": [1.0] * 10, "frontend_mem": [None] * 5 + [5.0] * 5}
        self.assertEqual(diagnose_telemetry(self.timestamps, metrics, alert_time=300), [])


class LogCorroborationTests(unittest.TestCase):
    def setUp(self):
        downstream = TelemetryFinding("downstream", "delay", "downstream_latency-90", 100, 0.01, 0.11)
        upstream = TelemetryFinding("upstream", "delay", "upstream_latency-90", 30, 0.5, 2.0)
        self.findings = [downstream, upstream]

    def test_counts_only_nonempty_entries_in_the_two_windows(self):
        logs = [(99, "service", "too early"), (100, "service", "before"),
                (399, "service", " "), (400, "service", "after"),
                (699, "service", "after"), (700, "service", "too late")]
        self.assertEqual(summarize_log_activity(logs, alert_time=400), {"service": (1, 2)})

    def test_promotes_larger_absolute_latency_rise_supported_by_logs(self):
        activity = {"downstream": (10, 10), "upstream": (20, 20)}
        ranked = corroborate_with_logs(self.findings, activity)
        self.assertEqual([finding.service for finding in ranked], ["upstream", "downstream"])

    def test_keeps_metrics_order_when_log_coverage_is_missing_or_weaker(self):
        for activity in ({}, {"downstream": (10, 10), "upstream": (20, 3)}):
            with self.subTest(activity=activity):
                self.assertEqual(corroborate_with_logs(self.findings, activity), self.findings)

    def test_log_activity_does_not_override_a_resource_hypothesis(self):
        cpu = TelemetryFinding("worker", "cpu", "worker_cpu", 10, 0.1, 1.0)
        findings = [cpu, *self.findings]
        activity = {"downstream": (10, 10), "upstream": (20, 20)}
        self.assertEqual(corroborate_with_logs(findings, activity), findings)


if __name__ == "__main__":
    unittest.main()
