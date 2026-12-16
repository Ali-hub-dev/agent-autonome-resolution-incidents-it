"""API et tableau de bord du laboratoire de résolution d'incidents."""

import os
import sqlite3
from argparse import ArgumentParser
from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
from threading import BoundedSemaphore, Lock, Timer
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StrictBool

from diagnostic_api import create_router
from incident_engine import IncidentMemory, run_incident
from incident_lab import LabState, Scenario, execute_scenario, load_agent, probe, serve_lab
from incident_monitor import LatencyMonitor


WEB = Path(__file__).resolve().parent / "web"


class IncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: Scenario
    allow_remediation: StrictBool = False


class IncidentEvent(BaseModel):
    event: str
    message: str
    at: datetime
    details: dict[str, Any]


class IncidentSummary(BaseModel):
    id: UUID
    scenario: Scenario
    status: Literal["healthy", "resolved", "escalated"]
    started_at: datetime
    source: Literal["manual", "monitoring", "operator"] = "manual"


class IncidentDetail(IncidentSummary):
    events: list[IncidentEvent]


class RepairResult(IncidentDetail):
    truth: dict[str, Any] | None = None


class IncidentHistory:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS incident_runs (
                id TEXT PRIMARY KEY, scenario TEXT NOT NULL, status TEXT NOT NULL,
                started_at TEXT NOT NULL, document TEXT NOT NULL
            )""")

    def save(self, incident):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO incident_runs VALUES (?, ?, ?, ?, ?)", (
                str(incident.id), incident.scenario.value, incident.status, incident.started_at.isoformat(),
                incident.model_dump_json(),
            ))

    def recent(self, limit):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""SELECT id, scenario, status, started_at,
                                  COALESCE(json_extract(document, '$.source'), 'manual') AS source
                                  FROM incident_runs
                                  ORDER BY started_at DESC, id DESC LIMIT ?""", (limit,))
            return [IncidentSummary(**dict(row)) for row in rows]

    def get(self, incident_id):
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute("SELECT document FROM incident_runs WHERE id = ?", (str(incident_id),)).fetchone()
            return IncidentDetail.model_validate_json(row[0]) if row else None


def execute_and_record(app, scenario, source, runner):
    incident_id = uuid4()
    started_at = datetime.now(timezone.utc)
    events = []

    def report(event, message, **details):
        events.append(IncidentEvent(event=event, message=message, at=datetime.now(timezone.utc), details=details))

    runner(str(incident_id), app.state.memory, report)
    incident = IncidentDetail(id=incident_id, scenario=scenario, status=events[-1].event,
                              started_at=started_at, source=source, events=events)
    app.state.history.save(incident)
    return incident


def create_app(database=None, runner=execute_scenario, *, monitor_enabled=True, model_path=None, cases_dir=None):
    path = Path(database or os.environ.get("INCIDENT_DB", "var/incidents.sqlite3"))
    capacity = BoundedSemaphore(2)

    @asynccontextmanager
    async def lifespan(app):
        path.parent.mkdir(parents=True, exist_ok=True)
        app.state.memory = IncidentMemory(path)
        app.state.history = IncidentHistory(path)
        app.state.monitor = None
        app.state.lab_state = None
        app.state.repair_lab = None
        if not monitor_enabled:
            yield
            return

        demo_delay = float(os.environ.get("INCIDENT_DEMO_AFTER", "0"))
        # Par défaut, la sonde détecte et diagnostique, puis attend l'autorisation donnée depuis la boutique.
        # AUTO_REMEDIATION=1 l'autorise à réparer seule (démonstration autonome, CI).
        auto_remediation = os.environ.get("AUTO_REMEDIATION", "0") == "1"
        state = LabState(Scenario.HEALTHY)
        agent_lock = Lock()  # une seule intervention à la fois sur la mini-boutique

        def run_on_lab(incident_id, memory, report, *, initial_samples=None, allow_remediation):
            return run_incident(incident_id, state, measure, memory, report, initial_samples=initial_samples,
                                agent=load_agent(str(model_path) if model_path else None),
                                allow_remediation=allow_remediation)

        def respond(samples):
            def handle(incident_id, memory, report):
                report("alert", "La sonde continue a détecté trois réponses lentes consécutives.")
                return run_on_lab(incident_id, memory, report, initial_samples=samples,
                                  allow_remediation=auto_remediation)

            with agent_lock:
                incident = execute_and_record(app, Scenario.SLOW, "monitoring", handle)
            state.alert_waiting = incident.status == "escalated" and \
                incident.events[-1].details.get("reason") == "approval_required"
            return incident.id

        def repair_lab():
            """Bouton « Autoriser l'agent à réparer » du tableau de bord : l'autorisation est donnée par ce clic."""
            def handle(incident_id, memory, report):
                report("started", "Réparation autorisée par l'opérateur depuis le tableau de bord.")
                return run_on_lab(incident_id, memory, report, allow_remediation=True)

            with agent_lock:
                incident = execute_and_record(app, Scenario.SLOW, "operator", handle)
            state.alert_waiting = False
            return incident

        app.state.lab_state = state
        app.state.repair_lab = repair_lab

        # La mini-boutique surveillée a une adresse fixe (8100 par défaut) pour qu'on puisse l'ouvrir.
        # Si le port est pris, elle démarre sur un port libre.
        host = os.environ.get("LAB_HOST", "127.0.0.1")
        try:
            lab = serve_lab(state, int(os.environ.get("LAB_PORT", "8100")), host)
            port = lab.__enter__()
        except OSError:
            lab = serve_lab(state, 0, host)
            port = lab.__enter__()
        app.state.lab_url = f"http://127.0.0.1:{os.environ.get('LAB_PUBLIC_PORT', port)}/"

        def measure(route):
            return probe(port, route)

        try:
            with LatencyMonitor(measure, respond) as monitor:
                app.state.monitor = monitor
                demo = Timer(demo_delay, state.start_backup) if demo_delay > 0 else None
                if demo is not None:
                    demo.start()
                try:
                    yield
                finally:
                    if demo is not None:
                        demo.cancel()
                        demo.join()
        finally:
            lab.__exit__(None, None, None)

    app = FastAPI(title="Agent de résolution d’incidents IT", version="1.1.0", lifespan=lifespan)
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")
    path.parent.mkdir(parents=True, exist_ok=True)
    app.include_router(create_router(path, model_path, cases_dir))

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(WEB / "index.html")

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/v1/monitoring")
    def monitoring_status():
        monitor = app.state.monitor
        if monitor is None:
            return {"status": "disabled"}
        lab = app.state.lab_state
        return {**monitor.snapshot(), "lab_url": app.state.lab_url,
                "fault_active": lab.fault_active(), "awaiting_approval": lab.alert_waiting}

    @app.post("/api/v1/monitoring/repair", response_model=RepairResult)
    def repair_monitored_lab():
        """Autorise l'agent entraîné à réparer la panne en cours sur la mini-boutique surveillée."""
        if app.state.repair_lab is None:
            raise HTTPException(503, "Surveillance inactive.")
        incident = app.state.repair_lab()
        return RepairResult(**incident.model_dump(), truth=app.state.lab_state.truth())

    @app.get("/api/v1/incidents", response_model=list[IncidentSummary])
    def list_incidents(limit: int = Query(default=20, ge=1, le=100)):
        return app.state.history.recent(limit)

    @app.get("/api/v1/incidents/{incident_id}", response_model=IncidentDetail)
    def read_incident(incident_id: UUID):
        incident = app.state.history.get(incident_id)
        if incident is None:
            raise HTTPException(404, "Incident introuvable.")
        return incident

    @app.post("/api/v1/incidents", response_model=IncidentDetail, status_code=201)
    def start_incident(request: IncidentRequest, response: Response):
        if not capacity.acquire(blocking=False):
            raise HTTPException(503, "Deux simulations sont déjà en cours. Réessaie dans quelques secondes.",
                                headers={"Retry-After": "5"})
        try:
            def simulate(incident_id, memory, report):
                return runner(request.scenario.value, incident_id, memory, report,
                              allow_remediation=request.allow_remediation)

            incident = execute_and_record(app, request.scenario, "manual", simulate)
            response.headers["Location"] = f"/api/v1/incidents/{incident.id}"
            return incident
        finally:
            capacity.release()

    return app


app = create_app()


def main():
    import uvicorn

    parser = ArgumentParser(description="Démarre l’agent d’incidents sur l’interface locale.")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Le port doit être compris entre 1 et 65535.")
    uvicorn.run(app, host="127.0.0.1", port=args.port)
