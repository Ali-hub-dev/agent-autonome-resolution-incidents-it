"""Routes FastAPI de l'agent entraîné sur RCAEval : diagnostic, action autorisée et vérification.

L'incident choisi est rejoué par `remediation.ReplayEnvironment`. L'agent classe les services, choisit
l'action corrective du type de panne, n'agit que si `allow_remediation` est vrai, puis vérifie le
rétablissement avec le même modèle. Une confiance faible, un service qui stocke des données ou un
échec de vérification déclenchent une escalade. Chaque exécution est journalisée dans SQLite.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL = ROOT / "models" / "diagnostic.joblib"
DEFAULT_CASES = ROOT / "data" / "sample" / "rcaeval"
CASE_PATTERN = r"^re2(ob|ss|tt)_[a-z0-9-]+_(cpu|mem|disk|delay|loss|socket)_[1-9]$"


class DiagnosisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: str = Field(pattern=CASE_PATTERN, description="Identifiant d'un incident RCAEval disponible localement.")
    allow_remediation: StrictBool = Field(default=False, description="Autorise l'agent à exécuter l'action corrective.")


class DiagnosisJournal:
    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS diagnoses (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, case_id TEXT NOT NULL,
                decision TEXT NOT NULL, document TEXT NOT NULL
            )""")

    def save(self, document: dict) -> None:
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO diagnoses VALUES (?, ?, ?, ?, ?)", (
                document["id"], document["created_at"], document["case"], document["status"], json.dumps(document),
            ))

    def recent(self, limit: int) -> list[dict]:
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute("SELECT document FROM diagnoses ORDER BY created_at DESC, id DESC LIMIT ?", (limit,))
            return [json.loads(row[0]) for row in rows]


def _ground_truth(cases_dir: Path) -> dict[str, dict]:
    index = cases_dir / "cases.parquet"
    if not index.is_file():
        return {}
    import pyarrow.parquet as parquet

    rows = parquet.read_table(index, columns=["case", "root_cause_service", "fault"]).to_pylist()
    return {row["case"]: {"service": row["root_cause_service"], "fault": row["fault"]} for row in rows}


def create_router(database: Path, model_path: Path | None = None, cases_dir: Path | None = None) -> APIRouter:
    model_path = Path(model_path or os.environ.get("DIAGNOSTIC_MODEL", DEFAULT_MODEL))
    cases_dir = Path(cases_dir or os.environ.get("DIAGNOSTIC_CASES", DEFAULT_CASES))
    router = APIRouter(prefix="/api/v1/diagnostic", tags=["agent entraîné"])
    journal = DiagnosisJournal(database)
    from incident_engine import IncidentMemory

    memory = IncidentMemory(database)
    state: dict[str, Any] = {}

    def agent():
        if "agent" not in state:
            if not model_path.is_file():
                raise HTTPException(503, "Modèle absent. Lance `dvc repro` ou `python train.py`.")
            from incident_ml import DiagnosticAgent

            state["agent"] = DiagnosticAgent.load(model_path)
            state["truth"] = _ground_truth(cases_dir)
        return state["agent"]

    def available_cases() -> list[str]:
        if not cases_dir.is_dir():
            return []
        return sorted(p.name for p in cases_dir.iterdir()
                      if (p / "metrics.parquet").is_file() and (p / "inject_time.txt").is_file())

    @router.get("/model")
    def model_card():
        metadata = dict(agent().metadata)
        test_metrics = ROOT / "metrics" / "test.json"
        if test_metrics.is_file():
            metadata["test"] = json.loads(test_metrics.read_text(encoding="utf-8"))
        return metadata

    @router.get("/cases")
    def list_cases():
        agent()
        return [{"case": case, "expected": state["truth"].get(case)} for case in available_cases()]

    @router.post("", status_code=201)
    def diagnose(request: DiagnosisRequest):
        diagnostic_agent = agent()
        if request.case not in available_cases():
            raise HTTPException(404, "Incident indisponible sur ce serveur.")
        expected = state["truth"].get(request.case)
        if expected is None:
            raise HTTPException(422, "Incident absent de l'index RCAEval : l'effet d'une action ne peut pas être rejoué.")
        from remediation import ReplayEnvironment, run_trained_incident

        incident_id = str(uuid4())
        events = []

        def report(event, message, **details):
            events.append({"event": event, "message": message,
                           "at": datetime.now(timezone.utc).isoformat(), "details": details})

        try:
            env = ReplayEnvironment.from_case(cases_dir / request.case, expected["service"], expected["fault"])
            run_trained_incident(incident_id, diagnostic_agent, env, memory, report,
                                 allow_remediation=request.allow_remediation)
        except (ValueError, OSError) as error:
            raise HTTPException(422, f"Données d'incident inexploitables : {error}") from error

        diagnosis = next(item["details"] for item in events if item["event"] == "diagnosis")
        leader = diagnosis["hypotheses"][0]
        action = next((item["details"] for item in events if item["event"] == "action"), None)
        document = {
            "id": incident_id, "created_at": datetime.now(timezone.utc).isoformat(), "case": request.case,
            "status": events[-1]["event"], "allow_remediation": request.allow_remediation,
            "root_cause": {"service": leader["service"], "fault": leader["fault"]},
            "hypotheses": diagnosis["hypotheses"], "candidates": diagnosis["candidates"],
            "min_confidence": diagnostic_agent.min_confidence, "model_version": diagnosis["model_version"],
            "expected": expected,
            "correct": (leader["service"], leader["fault"]) == (expected["service"], expected["fault"]),
            "action": action["action"] if action else "none",
            "events": events,
        }
        journal.save(document)
        return document

    @router.get("/history")
    def history(limit: int = Query(default=20, ge=1, le=100)):
        return journal.recent(limit)

    return router
