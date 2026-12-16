import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from incident_api import create_app
from incident_engine import run_incident
from incident_lab import LabState, load_agent


URL = "/api/v1/incidents"


def run_with_controlled_timings(scenario, incident_id, memory, report, *, allow_remediation):
    state = LabState(scenario)
    report("started", "Service de test démarré.")

    def probe(path):
        return {"ok": True, "ms": 5 if path == "/live" else state.response_delay() * 1000}

    return run_incident(incident_id, state, probe, memory, report, agent=load_agent(),
                        allow_remediation=allow_remediation)


class IncidentApiTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "api.sqlite3"
        client = TestClient(create_app(self.database, runner=run_with_controlled_timings, monitor_enabled=False))
        self.client = client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)

    def test_dashboard_and_health(self):
        self.assertEqual(self.client.get("/api/v1/health").json(), {"status": "ok"})
        self.assertIn("Tableau de bord", self.client.get("/").text)
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)
        self.assertEqual(self.client.get(URL).json(), [])

    def test_create_resolved_incident_and_read_persisted_details(self):
        response = self.client.post(URL, json={"scenario": "slow", "allow_remediation": True})
        self.assertEqual(response.status_code, 201)
        detail = response.json()
        self.assertEqual(detail["status"], "resolved")
        self.assertEqual(response.headers["location"], f"{URL}/{detail['id']}")
        measures = {item["event"]: item["details"]["samples"] for item in detail["events"]
                    if item["event"] in ("monitoring", "verification")}
        self.assertEqual([sample["ms"] for sample in measures["monitoring"]], [550] * 3)
        self.assertEqual([sample["ms"] for sample in measures["verification"]], [30] * 3)

        with TestClient(create_app(self.database, runner=run_with_controlled_timings, monitor_enabled=False)) as restarted:
            self.assertEqual(restarted.get(response.headers["location"]).json(), detail)
            recent = restarted.get(URL, params={"limit": 1}).json()
            self.assertEqual(recent, [{key: value for key, value in detail.items() if key != "events"}])
            successor = restarted.post(URL, json={"scenario": "slow", "allow_remediation": True}).json()
            plan = next(event for event in successor["events"] if event["event"] == "plan")
            self.assertEqual(plan["details"]["similar_incidents"][0]["incident_id"], detail["id"])

    def test_security_signal_creates_an_escalated_incident_without_action(self):
        response = self.client.post(URL, json={"scenario": "security", "allow_remediation": True})
        self.assertEqual(response.status_code, 201)
        result = response.json()
        self.assertEqual(result["status"], "escalated")
        self.assertEqual(result["events"][-1]["details"]["reason"], "security_signal")
        self.assertNotIn("action", [event["event"] for event in result["events"]])

    def test_manual_remediation_requires_approval(self):
        incident = self.client.post(URL, json={"scenario": "slow"}).json()
        self.assertEqual(incident["status"], "escalated")
        self.assertEqual(incident["events"][-1]["details"]["reason"], "approval_required")
        self.assertNotIn("action", [event["event"] for event in incident["events"]])

    def test_rejects_unknown_scenarios_external_targets_and_invalid_queries(self):
        for body in ({"scenario": "custom"}, {"scenario": "slow", "url": "http://example.com"}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post(URL, json=body).status_code, 422)
        self.assertEqual(self.client.get(f"{URL}/{uuid4()}").status_code, 404)
        self.assertEqual(self.client.get(f"{URL}/bad-id").status_code, 422)
        self.assertEqual(self.client.get(f"{URL}?limit=101").status_code, 422)


class MonitoringIntegrationTests(unittest.TestCase):
    def test_monitor_detects_and_resolves_without_posting_an_incident(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"INCIDENT_DEMO_AFTER": "1", "AUTO_REMEDIATION": "1", "LAB_PORT": "0"}):
            with TestClient(create_app(Path(folder) / "monitored.sqlite3")) as client:
                never_posted = client.get(URL).json()
                self.assertEqual(never_posted, [])
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    info = client.get("/api/v1/monitoring").json()
                    if info["status"] == "healthy" and info["last_incident_id"]:
                        break
                    sleep(0.15)
                else:
                    self.fail(f"Le rétablissement n’a pas été confirmé : {info}")

                self.assertTrue(info["lab_url"].startswith("http://127.0.0.1:"))
                summaries = client.get(URL).json()
                self.assertEqual(len(summaries), 1)
                detail = client.get(f"{URL}/{info['last_incident_id']}").json()
                self.assertEqual((detail["source"], detail["status"]), ("monitoring", "resolved"))
                self.assertEqual([item["event"] for item in detail["events"]],
                                 ["alert", "monitoring", "diagnosis", "plan", "action", "verification", "resolved"])
                before = detail["events"][1]["details"]["samples"]
                after = detail["events"][5]["details"]["samples"]
                self.assertTrue(all(sample["ms"] > 250 for sample in before))
                self.assertTrue(all(sample["ms"] <= 250 for sample in after))


class ShopAgentTests(unittest.TestCase):
    """Sans AUTO_REMEDIATION, la sonde attend l'autorisation donnée depuis le tableau de bord."""

    def post(self, url, path):
        from urllib.request import Request, urlopen
        with urlopen(Request(url + path, method="POST"), timeout=30) as response:
            return json.loads(response.read())

    def test_probe_waits_then_dashboard_authorizes_the_repair(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"LAB_PORT": "0", "AUTO_REMEDIATION": "0"}):
            with TestClient(create_app(Path(folder) / "shop.sqlite3")) as client:
                lab = client.get("/api/v1/monitoring").json()["lab_url"].rstrip("/")
                self.assertEqual(self.post(lab, "/panne?type=socket"), {"started": True})
                deadline = monotonic() + 12
                while monotonic() < deadline:
                    info = client.get("/api/v1/monitoring").json()
                    if info["last_incident_id"]:
                        break
                    sleep(0.15)
                waiting = client.get(f"{URL}/{info['last_incident_id']}").json()
                self.assertEqual(waiting["status"], "escalated")
                self.assertEqual(waiting["events"][-1]["details"]["reason"], "approval_required")
                self.assertNotIn("action", [event["event"] for event in waiting["events"]])

                self.assertTrue(client.get("/api/v1/monitoring").json()["awaiting_approval"])
                fixed = client.post("/api/v1/monitoring/repair").json()
                self.assertEqual((fixed["source"], fixed["status"]), ("operator", "resolved"))
                self.assertFalse(client.get("/api/v1/monitoring").json()["fault_active"])
                self.assertEqual(fixed["truth"]["service"], "emailservice")
                action = next(event for event in fixed["events"] if event["event"] == "action")
                self.assertEqual(action["details"]["action"], "recycle_connections")
