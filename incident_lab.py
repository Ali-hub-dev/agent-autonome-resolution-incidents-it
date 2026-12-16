"""Laboratoire en direct : une mini-boutique dont l'agent entraîné diagnostique et corrige les pannes.

Deux couches cohabitent :

- **le serveur HTTP est réel** : `/service` répond vraiment en 30 ms ou en 550 ms selon la panne,
  et la sonde mesure ce temps sur le réseau local ;
- **les métriques des 12 services d'Online Boutique sont rejouées** depuis un incident RCAEval réel
  (`data/sample/rcaeval/`), en accéléré : l'agent observe cinq minutes de métriques sans attendre
  cinq minutes.

Chaque scénario active une panne sur un service. Quand l'agent applique la bonne action sur le bon
service, la panne disparaît : le serveur redevient rapide et les métriques redeviennent normales.
"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from functools import lru_cache
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from incident_engine import IncidentMemory, run_incident
from remediation import VERIFICATION_DELAY_SECONDS, VERIFICATION_SECONDS, Action, ReplayEnvironment

ROOT = Path(__file__).resolve().parent
SLOW_SECONDS = 0.55
FAST_SECONDS = 0.03


class Scenario(str, Enum):
    SLOW = "slow"
    HEALTHY = "healthy"
    UNKNOWN = "unknown"
    SECURITY = "security"
    PERSISTENT = "persistent"
    DISK = "disk"


@dataclass(frozen=True)
class Fault:
    """Panne injectée dans la mini-boutique. Seul le laboratoire la connaît, jamais l'agent."""
    service: str
    fault: str
    recording: str
    process: str


BACKUP = Fault("currencyservice", "cpu", "re2ob_currencyservice_cpu_1", "sauvegarde compressée")
FAULTS = {
    Scenario.SLOW: BACKUP,
    Scenario.SECURITY: BACKUP,
    Scenario.PERSISTENT: BACKUP,
    Scenario.UNKNOWN: Fault("currencyservice", "socket", "re2ob_currencyservice_socket_1", "fuite de connexions"),
    Scenario.DISK: Fault("productcatalogservice", "disk", "re2ob_productcatalogservice_disk_1", "écriture de journaux"),
}

# Pannes que l'on peut déclencher depuis la page de la boutique. Chacune rejoue un incident de test
# RCAEval réel (jamais vu à l'entraînement) ; la dernière est un piège où le modèle se trompe de type.
SHOP_FAULTS = {
    "cpu": BACKUP,
    "delay": Fault("checkoutservice", "delay", "re2ob_checkoutservice_delay_1", "règle réseau qui ralentit"),
    "socket": Fault("emailservice", "socket", "re2ob_emailservice_socket_1", "fuite de connexions"),
    "loss": Fault("recommendationservice", "loss", "re2ob_recommendationservice_loss_1", "perte de paquets"),
    "disk": FAULTS[Scenario.DISK],
}


def cases_dir() -> Path:
    return Path(os.environ.get("DIAGNOSTIC_CASES", ROOT / "data" / "sample" / "rcaeval"))


@lru_cache(maxsize=1)
def load_agent(path: str | None = None):
    from incident_ml import DiagnosticAgent

    model = Path(path or os.environ.get("DIAGNOSTIC_MODEL", ROOT / "models" / "diagnostic.joblib"))
    if not model.is_file():
        raise FileNotFoundError(f"Modèle entraîné absent : {model}. Lance `dvc repro` ou `python train.py`.")
    return DiagnosticAgent.load(model)


class LabState:
    def __init__(self, scenario):
        scenario = Scenario(scenario)
        self._lock = Lock()
        self._fault = FAULTS.get(scenario)
        # Seconde cause cachée : la latence persiste même quand la panne principale est corrigée.
        self._hidden_delay = scenario == Scenario.PERSISTENT
        self._security_signals = ["unexpected_admin_login"] if scenario == Scenario.SECURITY else []
        self._events = [f"{self._fault.process}_started"] if self._fault else []
        self._env = self._environment(self._fault or BACKUP, active=self._fault is not None)
        self._after_action = None
        # Vrai quand la sonde a détecté la panne et que l'agent attend une autorisation.
        self.alert_waiting = False

    @staticmethod
    def _environment(fault, active):
        return ReplayEnvironment.from_case(cases_dir() / fault.recording, fault.service, fault.fault,
                                           fault_active=active)

    # --- Comportement réel du serveur HTTP ---
    def response_delay(self):
        with self._lock:
            slow = (self._fault is not None and self._env.fault_active) or self._hidden_delay
            return SLOW_SECONDS if slow else FAST_SECONDS

    def start_fault(self, kind="cpu"):
        """Déclenche une panne de `SHOP_FAULTS`. Sans effet si une panne est déjà active."""
        fault = SHOP_FAULTS[kind]
        with self._lock:
            if self._fault is not None and self._env.fault_active:
                return False
            self._fault = fault
            self._env = self._environment(fault, active=True)
            self._after_action = None
            self.alert_waiting = False
            self._events.append(f"{fault.process}_started")
            return True

    def start_backup(self):
        """Panne programmée de la démonstration : la sauvegarde qui sature le CPU."""
        return self.start_fault("cpu")

    def truth(self):
        """La vraie panne, révélée sur la page seulement après l'intervention de l'agent."""
        with self._lock:
            if self._fault is None:
                return None
            return {"service": self._fault.service, "fault": self._fault.fault, "process": self._fault.process,
                    "active": self._env.fault_active}

    def fault_active(self):
        with self._lock:
            return (self._fault is not None and self._env.fault_active) or self._hidden_delay

    def shop_status(self):
        """Ce qu'affiche la page de la boutique : tâches de fond et variation des métriques de chaque service."""
        reference, current = self.inspect_metrics()
        families = {"cpu": "cpu", "mem": "mem", "latency-90": "latency"}
        # Mêmes services que ceux que le modèle classe : toute famille de métriques compte.
        from incident_ml import FAMILIES
        names = {column.rpartition("_")[0] for column in reference.columns
                 if column.rpartition("_")[2] in FAMILIES and column.rpartition("_")[0]}
        services = []
        for service in names:
            row = {"service": service}
            for key, name in (("cpu", "cpu"), ("mem", "mem"), ("latency", "latency-90")):
                column_name = f"{service}_{name}"
                if column_name not in reference.columns:
                    row[key] = None
                    continue
                before = reference[column_name].astype(float).mean()
                after = current[column_name].astype(float).mean()
                row[key] = None if not before or before != before or after != after else round(100 * (after / before - 1))
            services.append(row)
        return {**self.inspect_system(), "fault_active": self.fault_active(), "alert_waiting": self.alert_waiting,
                "services": sorted(services, key=lambda item: item["service"])}

    # --- Ce que les agents peuvent observer ---
    def inspect_metrics(self):
        """Fenêtre de référence et fenêtre observée des métriques des 12 services."""
        with self._lock:
            current = self._after_action if self._after_action is not None else self._env.incident_window()
            return self._env.reference_window(), current

    def inspect_system(self):
        with self._lock:
            running = [self._fault.process] if self._fault is not None and self._env.fault_active else []
            return {"background_jobs": running}

    def inspect_logs(self):
        with self._lock:
            return {"events": list(self._events)}

    def inspect_security(self):
        return {"signals": list(self._security_signals)}

    # --- Action de l'agent ---
    def apply_action(self, service: str, action: Action) -> dict:
        """Exécute l'action et avance le temps des métriques. L'effet dépend de la vraie panne."""
        with self._lock:
            self._env.apply(service, action)
            self._events.append(f"{action.name}:{service}")
            self._after_action = self._env.observe(VERIFICATION_DELAY_SECONDS, VERIFICATION_SECONDS)
            return {"service": service, "action": action.name}


SHOP_PAGE = ROOT / "web" / "boutique.html"


class LabServer(ThreadingHTTPServer):
    def __init__(self, state, port=0, host="127.0.0.1"):
        self.state = state
        super().__init__((host, port), LabHandler)


class LabHandler(BaseHTTPRequestHandler):
    def _send(self, status, payload, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/service":
            sleep(self.server.state.response_delay())
        elif self.path == "/":
            self._send(200, SHOP_PAGE.read_bytes(), "text/html; charset=utf-8")
            return
        elif self.path == "/status.json":
            self._send(200, json.dumps(self.server.state.shop_status()).encode(), "application/json")
            return
        elif self.path != "/live":
            self.send_error(404)
            return
        self._send(200, b"OK\n", "text/plain")

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path == "/panne":
            kind = parse_qs(url.query).get("type", ["cpu"])[0]
            if kind not in SHOP_FAULTS:
                self.send_error(400)
                return
            started = self.server.state.start_fault(kind)
            self._send(200 if started else 409, json.dumps({"started": started}).encode(), "application/json")
        else:
            self.send_error(404)

    def log_message(self, format, *args):
        # Le journal de l'incident contient déjà les résultats des sondes.
        pass


def probe(port, path):
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    start = monotonic()
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read()
        return {
            "ok": response.status == 200 and body == b"OK\n",
            "status": response.status,
            "ms": round((monotonic() - start) * 1000, 1),
        }
    except (OSError, HTTPException) as error:
        return {"ok": False, "error": type(error).__name__}
    finally:
        connection.close()


@contextmanager
def serve_lab(state, port=0, host="127.0.0.1"):
    with LabServer(state, port, host) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def execute_scenario(scenario, incident_id, memory, report, *, allow_remediation=True, agent=None):
    agent = agent or load_agent()
    state = LabState(scenario)
    with serve_lab(state) as port:
        report("started", f"Mini-boutique démarrée sur le port local {port}.")
        return run_incident(incident_id, state, lambda path: probe(port, path), memory, report,
                            agent=agent, allow_remediation=allow_remediation)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", choices=[item.value for item in Scenario], default=Scenario.SLOW.value)
    parser.add_argument("--journal", type=Path, default=Path("incidents.jsonl"))
    parser.add_argument("--memory", type=Path, help="Base SQLite (par défaut, à côté du journal).")
    args = parser.parse_args()
    memory_path = args.memory or args.journal.with_suffix(".sqlite3")
    if memory_path.resolve() == args.journal.resolve():
        parser.error("Le journal et la base SQLite doivent utiliser deux fichiers distincts.")
    memory = IncidentMemory(memory_path)
    incident_id = str(uuid4())

    with args.journal.open("a", encoding="utf-8") as journal:
        def report(event, message, **details):
            entry = {
                "at": datetime.now(timezone.utc).isoformat(),
                "incident_id": incident_id,
                "scenario": args.scenario,
                "event": event,
                **details,
            }
            journal.write(json.dumps(entry) + "\n")
            journal.flush()
            samples = details.get("samples", [])
            values = [f"{sample['ms']} ms" if sample["ok"] else "erreur HTTP" for sample in samples]
            print(f"{message} {' | '.join(values)}".rstrip(), flush=True)

        return execute_scenario(args.scenario, incident_id, memory, report)


if __name__ == "__main__":
    raise SystemExit(main())
