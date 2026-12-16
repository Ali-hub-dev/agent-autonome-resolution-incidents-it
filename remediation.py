"""Boucle d'action de l'agent entraîné : diagnostic, plan, action autorisée, vérification.

RCAEval est un enregistrement : on ne peut pas réparer le système d'origine. `ReplayEnvironment`
rejoue donc un incident réel seconde par seconde, comme un système vivant :

- avant l'action, l'agent observe les vraies métriques de l'incident ;
- l'action est comparée à la panne réellement injectée, que seul l'environnement connaît ;
- si l'action neutralise la panne (bon service et bonne action), les métriques qui suivent sont
  des métriques normales réelles, prises dans une partie de l'enregistrement antérieure à la panne
  et distincte de la fenêtre de référence ;
- sinon, la panne reste active : la phase de panne observée est rejouée en boucle.

L'agent ne voit que les métriques ; la vérification passe par le même modèle, qui doit ne plus
trouver aucun service en panne. Les actions reprennent les outils d'injection de RCAEval
(`stress-ng` pour CPU, mémoire et disque, `tc` pour la latence et la perte de paquets).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pandas as pd

from incident_ml import DiagnosticAgent, read_case

OBSERVATION_SECONDS = 300
VERIFICATION_DELAY_SECONDS = 30
VERIFICATION_SECONDS = 180
RECOVERY_RATIO = 0.5
PROTECTED_SERVICES = re.compile(r"(^|-)(db|mongo|mysql|redis|rabbitmq)($|-)")


@dataclass(frozen=True)
class Action:
    name: str
    label: str
    fault: str


ACTIONS = {
    "cpu": Action("stop_cpu_stressor", "Arrêter le processus qui sature le CPU du conteneur", "cpu"),
    "mem": Action("restart_container", "Redémarrer le conteneur pour libérer la mémoire", "mem"),
    "disk": Action("stop_disk_stressor", "Arrêter les écritures disque parasites", "disk"),
    "delay": Action("remove_network_delay", "Retirer la règle de latence réseau (tc qdisc)", "delay"),
    "loss": Action("remove_packet_loss", "Retirer la règle de perte de paquets (tc qdisc)", "loss"),
    "socket": Action("recycle_connections", "Recycler le pool de connexions du service", "socket"),
}


class ReplayEnvironment:
    """Rejoue un incident RCAEval et simule l'effet d'une action corrective."""

    def __init__(self, metrics: pd.DataFrame, alert_time: int, root_service: str, fault: str,
                 window_seconds: int = OBSERVATION_SECONDS, fault_active: bool = True):
        self._data = metrics.set_index("time").sort_index()
        self._data = self._data[~self._data.index.duplicated()]
        self.alert_time = int(alert_time)
        self.window = window_seconds
        self.clock = self.alert_time + window_seconds
        self._root = (root_service, fault)  # vérité terrain : jamais exposée à l'agent
        self.fixed_at: int | None = None
        self.actions: list[dict] = []
        start = int(self._data.index.min())
        # Partie normale rejouée après une correction : distincte de la fenêtre de référence.
        self._recovery = (start, self.alert_time - window_seconds)
        if self._recovery[1] - self._recovery[0] < 60:
            raise ValueError("Pas assez de mesures normales pour rejouer un rétablissement.")
        if not fault_active:
            self.fixed_at = self.alert_time  # système sain : uniquement des mesures normales

    @property
    def fault_active(self) -> bool:
        return self.fixed_at is None

    @classmethod
    def from_case(cls, folder: Path, root_service: str, fault: str, fault_active: bool = True) -> "ReplayEnvironment":
        metrics, alert_time = read_case(folder)
        return cls(metrics, alert_time, root_service, fault, fault_active=fault_active)

    def _rows(self, start: int, end: int) -> pd.DataFrame:
        seconds = range(int(start), int(end))
        first, last = self._recovery
        length = last - first
        sources = [self._source(t, first, length) for t in seconds]
        frame = self._data.reindex(sources)
        frame.index = list(seconds)
        return frame.rename_axis("time").reset_index()

    def _source(self, t: int, first: int, length: int) -> int:
        if self.fixed_at is not None and t >= self.fixed_at:
            return first + (t - self.fixed_at) % length  # rétabli : mesures normales réelles
        if t >= self.alert_time + self.window:
            # Panne non corrigée : elle reste active. On rejoue en boucle la phase de panne observée,
            # car certains enregistrements RCAEval s'arrêtent avant la fin de l'injection.
            return self.alert_time + (t - self.alert_time) % self.window
        return t

    def reference_window(self) -> pd.DataFrame:
        return self._rows(self.alert_time - self.window, self.alert_time)

    def incident_window(self) -> pd.DataFrame:
        return self._rows(self.alert_time, self.alert_time + self.window)

    def apply(self, service: str, action: Action) -> bool:
        """Apply an action at the current clock. Returns True when the injected fault is neutralized."""
        effective = self.fixed_at is None and (service, action.fault) == self._root
        if effective:
            self.fixed_at = self.clock
        self.actions.append({"at": self.clock, "service": service, "action": action.name})
        return effective

    def observe(self, delay: int, duration: int) -> pd.DataFrame:
        start = self.clock + delay
        self.clock = start + duration
        return self._rows(start, self.clock)


def recovered(initial_score: float, check: dict) -> bool:
    """Le rétablissement exige un score sous le seuil ET au moins divisé par deux.

    Sans la seconde condition, une panne au signal faible (score initial 0,34 par exemple) pourrait
    passer pour résolue après une mauvaise action, simplement parce que son score reste vers 0,27.
    """
    leader = check["hypotheses"][0]["score"]
    return check["decision"] != "diagnosis" and leader <= RECOVERY_RATIO * initial_score


Report = Callable[..., None]


def run_trained_incident(incident_id: str, agent: DiagnosticAgent, env: ReplayEnvironment, memory, report: Report,
                         *, allow_remediation: bool = False) -> int:
    """Run the full loop. Returns 0 when resolved, 2 when escalated to a human."""
    reference = env.reference_window()
    report("alert", "Alerte reçue. Cinq minutes de métriques observées sur tous les services.",
           alert_time=env.alert_time)
    result = agent.diagnose_windows(reference, env.incident_window())
    report("diagnosis", "Services classés par le modèle entraîné.", attempt=1,
           hypotheses=result["hypotheses"], candidates=result["candidates"], model_version=result["model_version"])
    if result["decision"] != "diagnosis":
        report("escalated", "Confiance insuffisante. Aucune action automatique.", reason="low_confidence",
               min_confidence=result["min_confidence"])
        return 2

    service, fault = result["root_cause"]["service"], result["root_cause"]["fault"]
    action = ACTIONS[fault]
    if PROTECTED_SERVICES.search(service):
        report("escalated", f"{service} stocke des données. Action réservée à un humain.",
               reason="protected_service", service=service, action=action.name)
        return 2

    cause = f"rcaeval:{fault}"
    similar = memory.similar_resolutions(cause)
    report("plan", f"{action.label} sur {service}. Historique consulté ({len(similar)} correspondances).",
           service=service, fault=fault, action=action.name, similar_incidents=similar, authorized=allow_remediation)
    if not allow_remediation:
        report("escalated", "L'action attend une validation humaine.", reason="approval_required",
               service=service, action=action.name)
        return 2

    env.apply(service, action)
    report("action", f"Action exécutée : {action.label} sur {service}.", service=service, action=action.name)

    check = agent.diagnose_windows(reference, env.observe(VERIFICATION_DELAY_SECONDS, VERIFICATION_SECONDS))
    leader = check["hypotheses"][0]
    report("verification", f"Trois minutes de mesures après l'action. Score de panne le plus haut : "
           f"{leader['score']:.2f} ({leader['service']}), contre {result['hypotheses'][0]['score']:.2f} avant l'action.",
           hypotheses=check["hypotheses"], threshold=check["min_confidence"], recovery_ratio=RECOVERY_RATIO)
    if recovered(result["hypotheses"][0]["score"], check):
        report("resolved", "Incident résolu : plus aucun service anormal.", cause=cause, service=service,
               action=action.name)
        memory.remember(incident_id, cause, action.name)
        return 0

    # Une seule action automatique par incident. Le second diagnostic aide l'opérateur.
    report("diagnosis", "La panne persiste après l'action. Nouveau diagnostic.", attempt=2,
           hypotheses=check["hypotheses"], probable_cause=check["root_cause"])
    report("escalated", "Rétablissement non confirmé. Intervention humaine requise.", reason="verification_failed")
    return 2
