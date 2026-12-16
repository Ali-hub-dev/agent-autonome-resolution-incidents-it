import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from incident_engine import IncidentMemory
from incident_ml import DiagnosticAgent
from remediation import ACTIONS, PROTECTED_SERVICES, ReplayEnvironment, recovered, run_trained_incident
import test_incident_ml as shared
from test_incident_ml import ALERT, synthetic_metrics


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.metrics = synthetic_metrics("cart", "mem", seed=3)
        # Les données synthétiques commencent 600 s avant l'alerte : 300 s de rétablissement disponibles.
        self.env = ReplayEnvironment(self.metrics, ALERT, "cart", "mem")

    def test_right_action_replays_normal_data(self):
        self.assertTrue(self.env.apply("cart", ACTIONS["mem"]))
        after = self.env.observe(30, 120)
        self.assertLess(after["cart_mem"].mean(), 1.5)
        self.assertEqual(len(after), 120)

    def test_wrong_action_keeps_the_fault_active(self):
        self.assertFalse(self.env.apply("cart", ACTIONS["cpu"]))
        self.assertFalse(ReplayEnvironment(self.metrics, ALERT, "cart", "mem").apply("email", ACTIONS["mem"]))
        after = self.env.observe(30, 600)  # au-delà de la fin de l'enregistrement
        self.assertGreater(after["cart_mem"].min(), 4)
        self.assertEqual(self.env.actions[0]["action"], "stop_cpu_stressor")

    def test_not_enough_normal_data_is_refused(self):
        with self.assertRaises(ValueError):
            ReplayEnvironment(self.metrics[self.metrics["time"] >= ALERT - 320], ALERT, "cart", "mem")

    def test_recovery_needs_threshold_and_halved_score(self):
        low = {"decision": "escalated", "hypotheses": [{"score": 0.2}]}
        self.assertTrue(recovered(0.9, low))
        self.assertFalse(recovered(0.34, low))
        self.assertFalse(recovered(0.9, {"decision": "diagnosis", "hypotheses": [{"score": 0.9}]}))

    def test_protected_services(self):
        for name in ("carts-db", "redis", "ts-auth-mongo", "rabbitmq"):
            self.assertTrue(PROTECTED_SERVICES.search(name), name)
        for name in ("checkoutservice", "ts-order-service", "carts"):
            self.assertFalse(PROTECTED_SERVICES.search(name), name)


class LoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Réutilise le petit modèle synthétique sans réexécuter ses tests dans ce module.
        shared.ModelTests.setUpClass()
        cls.model = shared.ModelTests.model

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory = IncidentMemory(Path(folder.name) / "memory.sqlite3")

    def run_loop(self, faulty="cart", fault="mem", family="mem", min_confidence=0.3, allow=True):
        agent = DiagnosticAgent({"model": self.model, "metadata": {
            "window_seconds": 300, "min_confidence": min_confidence, "version": "t"}})
        env = ReplayEnvironment(synthetic_metrics(faulty, family, seed=7), ALERT, faulty, fault)
        events = []
        code = run_trained_incident("id-1", agent, env, self.memory,
                                    lambda event, message, **details: events.append((event, details)),
                                    allow_remediation=allow)
        return code, events

    def test_authorized_loop_resolves_and_remembers(self):
        code, events = self.run_loop()
        self.assertEqual(code, 0)
        self.assertEqual([e for e, _ in events], ["alert", "diagnosis", "plan", "action", "verification", "resolved"])
        self.assertEqual(self.memory.similar_resolutions("rcaeval:mem")[0]["action"], "restart_container")

    def test_without_approval_no_action(self):
        code, events = self.run_loop(allow=False)
        self.assertEqual(code, 2)
        self.assertNotIn("action", [e for e, _ in events])
        self.assertEqual(events[-1][1]["reason"], "approval_required")

    def test_low_confidence_escalates(self):
        code, events = self.run_loop(min_confidence=1.01)
        self.assertEqual((code, events[-1][1]["reason"]), (2, "low_confidence"))

    def test_wrong_ground_truth_means_action_fails_verification(self):
        # L'environnement sait que la vraie panne est « cpu » : l'action « mem » est sans effet.
        code, events = self.run_loop(fault="cpu")
        self.assertEqual(code, 2)
        self.assertEqual(events[-1][1]["reason"], "verification_failed")
        self.assertEqual([e for e, _ in events].count("diagnosis"), 2)


if __name__ == "__main__":
    unittest.main()
