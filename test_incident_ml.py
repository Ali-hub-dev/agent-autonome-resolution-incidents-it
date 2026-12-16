import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from build_features import split_cases
from incident_api import create_app
from incident_ml import (
    CLASSES, NONE, DiagnosticAgent, extract_candidates, feature_names, rank_hypotheses, score_cases, summarize,
)
from train import make_model

ROOT = Path(__file__).resolve().parent
ALERT = 1_000


def synthetic_metrics(faulty="checkout", family="cpu", jump=5.0, seed=0, services=("checkout", "email", "cart")):
    rng = np.random.default_rng(seed)
    times = np.arange(ALERT - 600, ALERT + 600)
    frame = {"time": times}
    for service in services:
        for metric in ("cpu", "mem", "latency-90", "socket"):
            values = 1.0 + rng.normal(0, 0.05, times.size)
            if service == faulty and metric == family:
                values[times >= ALERT] += jump
            frame[f"{service}_{metric}"] = values
    return pd.DataFrame(frame)


def synthetic_table(cases=24):
    families = {"cpu": "cpu", "mem": "mem", "delay": "latency-90", "socket": "socket"}
    frames = []
    for i in range(cases):
        fault, family = list(families.items())[i % len(families)]
        faulty = ("checkout", "email", "cart")[i % 3]
        candidates = extract_candidates(synthetic_metrics(faulty, family, seed=i), ALERT).reset_index()
        candidates.insert(0, "case", f"case{i}")
        candidates.insert(1, "dataset", "SYNTH")
        candidates["label"] = np.where(candidates["service"] == faulty, fault, NONE)
        frames.append(candidates)
        healthy = extract_candidates(synthetic_metrics(jump=0.0, seed=1000 + i), ALERT).reset_index()
        healthy.insert(0, "case", f"case{i}#sain")
        healthy.insert(1, "dataset", "SYNTH")
        healthy["label"] = NONE
        frames.append(healthy)
    return pd.concat(frames, ignore_index=True)


class FeatureTests(unittest.TestCase):
    def test_extract_candidates_highlights_the_faulty_service(self):
        candidates = extract_candidates(synthetic_metrics("email", "cpu"), ALERT)
        self.assertEqual(list(candidates.columns), feature_names())
        self.assertEqual(candidates["cpu_z"].idxmax(), "email")
        self.assertGreater(candidates.loc["email", "cpu_gap"], 0)
        self.assertEqual(candidates.loc["email", "cpu_rank"], 1 / 3)
        # Famille absente : valeurs manquantes, rang au plus bas.
        self.assertTrue(candidates["diskio_z"].isna().all())
        self.assertTrue((candidates["diskio_rank"] == 1.0).all())

    def test_extract_candidates_rejects_unusable_metrics(self):
        with self.assertRaises(ValueError):
            extract_candidates(pd.DataFrame({"value": [1, 2]}), ALERT)
        with self.assertRaises(ValueError):
            extract_candidates(pd.DataFrame({"time": [1, 2], "foo_unknown": [1, 2]}), ALERT)

    def test_short_windows_give_missing_values(self):
        metrics = synthetic_metrics().iloc[590:603]
        self.assertTrue(extract_candidates(metrics, ALERT)["cpu_z"].isna().all())


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.table = synthetic_table()
        # Même famille que le modèle retenu ; peu d'exemples par classe, donc feuilles d'un seul exemple.
        cls.model = make_model("random_forest", {"n_estimators": 100, "max_depth": 8, "min_samples_leaf": 1}, seed=0)
        cls.model.fit(cls.table[feature_names()].to_numpy(dtype=float), cls.table["label"])

    def test_all_candidate_models_can_be_built(self):
        for name, params in {
            "logreg": {"C": 1.0},
            "hist_gradient_boosting": {"max_iter": 20, "learning_rate": 0.1, "max_leaf_nodes": 7,
                                       "l2_regularization": 0.0},
        }.items():
            model = make_model(name, params, seed=0)
            model.fit(self.table[feature_names()].to_numpy(dtype=float), self.table["label"])
            self.assertTrue(set(model.classes_) <= set(CLASSES))
        with self.assertRaises(ValueError):
            make_model("unknown", {}, seed=0)

    def test_rank_hypotheses_finds_root_cause_on_unseen_incident(self):
        candidates = extract_candidates(synthetic_metrics("cart", "mem", seed=99), ALERT)
        leader = rank_hypotheses(self.model, candidates)[0]
        self.assertEqual((leader.service, leader.fault), ("cart", "mem"))
        self.assertGreater(leader.score, 0.5)

    def test_score_cases_and_summary(self):
        result = score_cases(self.model, self.table)
        summary = summarize(result)
        self.assertEqual(summary["cases"], 24)
        self.assertGreaterEqual(summary["exact_rate"], 0.9)
        self.assertEqual(summary["abstention_rate"], 0.0)
        self.assertEqual(summary["healthy_windows"], 24)

    def test_agent_escalates_below_confidence_threshold(self):
        bundle = {"model": self.model, "metadata": {"window_seconds": 300, "min_confidence": 1.01, "version": "t"}}
        result = DiagnosticAgent(bundle).diagnose(synthetic_metrics("cart", "mem", seed=5), ALERT)
        self.assertEqual(result["decision"], "escalated")
        self.assertEqual(result["reason"], "low_confidence")
        self.assertIsNone(result["root_cause"])
        bundle["metadata"]["min_confidence"] = 0.0
        result = DiagnosticAgent(bundle).diagnose(synthetic_metrics("cart", "mem", seed=5), ALERT)
        self.assertEqual(result["root_cause"], {"service": "cart", "fault": "mem"})


class SplitTests(unittest.TestCase):
    def test_test_cases_never_reach_training(self):
        index = pd.read_parquet(ROOT / "data/sample/rcaeval/cases.parquet")
        params = {"data": {"train_suites": ["RE2-SS", "RE2-TT"], "train_ob_repetitions": [3],
                           "test_ob_repetitions": [1, 2]}}
        train, test = split_cases(index, params)
        self.assertEqual((len(train), len(test)), (210, 60))
        self.assertFalse({row["case"] for row in train} & {row["case"] for row in test})
        params["data"]["train_ob_repetitions"] = [1]
        with self.assertRaises(ValueError):
            split_cases(index, params)


@unittest.skipUnless((ROOT / "models/diagnostic.joblib").is_file(), "modèle non entraîné")
class DiagnosticApiTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        client = TestClient(create_app(Path(folder.name) / "api.sqlite3", monitor_enabled=False))
        self.client = client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)

    def test_model_card_and_cases(self):
        card = self.client.get("/api/v1/diagnostic/model").json()
        self.assertIn(card["model"], {"logreg", "random_forest", "hist_gradient_boosting"})
        cases = self.client.get("/api/v1/diagnostic/cases").json()
        self.assertIn("re2ob_checkoutservice_delay_1", [item["case"] for item in cases])

    def test_diagnosis_is_journaled_and_compared_with_ground_truth(self):
        response = self.client.post("/api/v1/diagnostic", json={"case": "re2ob_checkoutservice_delay_1"})
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["expected"], {"service": "checkoutservice", "fault": "delay"})
        self.assertTrue(body["correct"])
        # Sans autorisation : plan établi, aucune action, escalade.
        self.assertEqual(body["action"], "none")
        self.assertEqual(body["status"], "escalated")
        self.assertEqual(body["events"][-1]["details"]["reason"], "approval_required")
        history = self.client.get("/api/v1/diagnostic/history").json()
        self.assertEqual(history[0]["id"], body["id"])

    def test_authorized_action_is_executed_and_verified(self):
        body = self.client.post("/api/v1/diagnostic", json={
            "case": "re2ob_checkoutservice_delay_1", "allow_remediation": True}).json()
        self.assertEqual(body["action"], "remove_network_delay")
        self.assertEqual(body["status"], "resolved")
        self.assertEqual([e["event"] for e in body["events"]],
                         ["alert", "diagnosis", "plan", "action", "verification", "resolved"])
        # La résolution vérifiée alimente la mémoire consultée au plan suivant.
        again = self.client.post("/api/v1/diagnostic", json={
            "case": "re2ob_checkoutservice_delay_1", "allow_remediation": True}).json()
        plan = next(e for e in again["events"] if e["event"] == "plan")
        self.assertEqual(plan["details"]["similar_incidents"][0]["incident_id"], body["id"])

    def test_wrong_diagnosis_is_caught_by_verification(self):
        body = self.client.post("/api/v1/diagnostic", json={
            "case": "re2ob_productcatalogservice_disk_1", "allow_remediation": True}).json()
        self.assertFalse(body["correct"])
        self.assertEqual(body["status"], "escalated")
        self.assertEqual(body["events"][-1]["details"]["reason"], "verification_failed")

    def test_low_confidence_case_escalates_without_action(self):
        body = self.client.post("/api/v1/diagnostic", json={
            "case": "re2ob_currencyservice_socket_1", "allow_remediation": True}).json()
        self.assertEqual(body["status"], "escalated")
        self.assertEqual(body["action"], "none")
        self.assertEqual(body["events"][-1]["details"]["reason"], "low_confidence")

    def test_invalid_or_missing_cases_are_refused(self):
        self.assertEqual(self.client.post("/api/v1/diagnostic", json={"case": "../../etc/passwd"}).status_code, 422)
        self.assertEqual(self.client.post("/api/v1/diagnostic", json={"case": "re2ob_x_cpu_1", "x": 1}).status_code,
                         422)
        self.assertEqual(self.client.post("/api/v1/diagnostic", json={"case": "re2ob_adservice_cpu_1"}).status_code,
                         404)

    def test_missing_model_returns_503(self):
        with TemporaryDirectory() as folder:
            app = create_app(Path(folder) / "db.sqlite3", monitor_enabled=False, model_path=Path(folder) / "none")
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/v1/diagnostic/model").status_code, 503)


if __name__ == "__main__":
    unittest.main()
