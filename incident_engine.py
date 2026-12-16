"""Coordinateur, raisonnement et mémoire du laboratoire d'incidents."""

import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from statistics import median


THRESHOLD_MS = 250
SAMPLE_COUNT = 3
TELEMETRY_METRICS = {"cpu": "cpu", "mem": "mem", "diskio": "disk", "latency-90": "delay"}
TELEMETRY_WINDOW_SECONDS = 300
MIN_TELEMETRY_POINTS = 5
ANOMALY_THRESHOLD = 3.0
MIN_LOG_ENTRIES = 5
MIN_LATENCY_GAP_RATIO = 2.0


@dataclass(frozen=True)
class TelemetryFinding:
    service: str
    fault: str
    metric: str
    score: float
    before: float
    after: float


def diagnose_telemetry(timestamps, metrics, alert_time):
    """Rank hypotheses from telemetry alone. The first finding is the prediction."""
    normal = [i for i, t in enumerate(timestamps) if alert_time - TELEMETRY_WINDOW_SECONDS <= t < alert_time]
    incident = [i for i, t in enumerate(timestamps) if alert_time <= t < alert_time + TELEMETRY_WINDOW_SECONDS]
    findings = []

    for name, values in metrics.items():
        service, _, suffix = name.rpartition("_")
        if not service or suffix not in TELEMETRY_METRICS:
            continue
        before = [values[i] for i in normal if values[i] is not None and isfinite(values[i])]
        after = [values[i] for i in incident if values[i] is not None and isfinite(values[i])]
        if min(len(before), len(after)) < MIN_TELEMETRY_POINTS:
            continue

        reference, observed = median(before), median(after)
        deviation = median(abs(value - reference) for value in before)
        scale = max(1.4826 * deviation, 0.1 * abs(reference), 1e-12)
        score = (observed - reference) / scale
        if score >= ANOMALY_THRESHOLD:
            findings.append(TelemetryFinding(service, TELEMETRY_METRICS[suffix], name, score, reference, observed))

    # La latence indique un symptôme. Un signal de ressource est prioritaire.
    return sorted(findings, key=lambda item: (item.fault == "delay", -item.score, item.metric))


def summarize_log_activity(logs, alert_time):
    """Count nonempty application log entries in the same two windows as the metrics."""
    before, after = Counter(), Counter()
    for timestamp, service, message in logs:
        if timestamp is None or not service or not message or not message.strip():
            continue
        if alert_time - TELEMETRY_WINDOW_SECONDS <= timestamp < alert_time:
            before[service] += 1
        elif alert_time <= timestamp < alert_time + TELEMETRY_WINDOW_SECONDS:
            after[service] += 1
    return {service: (before[service], after[service]) for service in before.keys() | after.keys()}


def corroborate_with_logs(findings, activity):
    """Re-rank competing latency hypotheses when log coverage supports the larger shift."""
    if not findings or findings[0].fault != "delay":
        return findings

    leader = findings[0]
    before, after = activity.get(leader.service, (0, 0))
    if min(before, after) < MIN_LOG_ENTRIES:
        return findings

    gap = leader.after - leader.before
    alternatives = []
    for finding in findings[1:]:
        candidate_before, candidate_after = activity.get(finding.service, (0, 0))
        if (finding.fault == "delay" and finding.after - finding.before >= MIN_LATENCY_GAP_RATIO * gap
                and candidate_before >= before and candidate_after >= after):
            alternatives.append(finding)

    if not alternatives:
        return findings
    supported = max(alternatives, key=lambda finding: finding.after - finding.before)
    return [supported, *(finding for finding in findings if finding != supported)]


class IncidentMemory:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS resolved_incidents (
                    incident_id TEXT PRIMARY KEY,
                    cause TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resolved_at TEXT NOT NULL
                )"""
            )

    def similar_resolutions(self, cause):
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute(
                """SELECT incident_id, action FROM resolved_incidents WHERE cause = ?
                   ORDER BY resolved_at DESC LIMIT 3""",
                (cause,),
            )
            return [{"incident_id": incident_id, "action": action} for incident_id, action in rows]

    def remember(self, incident_id, cause, action):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                """INSERT INTO resolved_incidents VALUES (?, ?, ?, ?)
                   ON CONFLICT(incident_id) DO NOTHING""",
                (incident_id, cause, action, datetime.now(timezone.utc).isoformat()),
            )


def healthy(samples):
    return all(sample["ok"] and sample["ms"] <= THRESHOLD_MS for sample in samples)


def collect_evidence(state, probe, agent):
    """Les quatre agents travaillent en parallèle. L'agent métriques interroge le modèle entraîné."""
    def metrics_agent():
        return agent.diagnose_windows(*state.inspect_metrics())

    with ThreadPoolExecutor(max_workers=4) as agents:
        reports = {
            "metrics": agents.submit(metrics_agent),
            "system": agents.submit(state.inspect_system),
            "network": agents.submit(probe, "/live"),
            "security": agents.submit(state.inspect_security),
        }
        return {name: report.result() for name, report in reports.items()}


def run_incident(incident_id, state, probe, memory, report, *, agent, initial_samples=None, allow_remediation=True):
    """Boucle complète : mesure, diagnostic par le modèle entraîné, plan, action autorisée, vérification."""
    from remediation import ACTIONS, PROTECTED_SERVICES, recovered

    before = initial_samples if initial_samples is not None else [probe("/service") for _ in range(SAMPLE_COUNT)]
    report("monitoring", "Mesures initiales", samples=before, threshold_ms=THRESHOLD_MS)
    if healthy(before):
        report("healthy", "Serveur sain. Aucune intervention.")
        return 0
    if not all(sample["ok"] and sample["ms"] > THRESHOLD_MS for sample in before):
        report("escalated", "Lenteur non confirmée ou erreur HTTP.", reason="unconfirmed_slowdown")
        return 2

    findings = collect_evidence(state, probe, agent)
    diagnosis = findings["metrics"]
    report("diagnosis", "Le modèle entraîné a classé les 12 services ; les autres agents ont fait leur rapport.",
           attempt=1, hypotheses=diagnosis["hypotheses"], candidates=diagnosis["candidates"],
           model_version=diagnosis["model_version"], system=findings["system"],
           network=findings["network"], security=findings["security"])
    if findings["security"]["signals"]:
        report("escalated", "Signal de sécurité détecté. Intervention humaine requise.", reason="security_signal")
        return 2
    if diagnosis["decision"] != "diagnosis":
        report("escalated", "Le modèle n'est pas assez sûr de la cause. Intervention humaine requise.",
               reason="low_confidence", min_confidence=diagnosis["min_confidence"])
        return 2

    service, fault = diagnosis["root_cause"]["service"], diagnosis["root_cause"]["fault"]
    action = ACTIONS[fault]
    if PROTECTED_SERVICES.search(service):
        report("escalated", f"{service} stocke des données. Action réservée à un humain.",
               reason="protected_service", service=service, action=action.name)
        return 2

    cause = f"{service}:{fault}"
    similar = memory.similar_resolutions(cause)
    report("plan", f"{action.label} sur {service}. Historique consulté ({len(similar)} correspondances).",
           cause=cause, service=service, fault=fault, action=action.name, similar_incidents=similar,
           authorized=allow_remediation)
    if not allow_remediation:
        report("escalated", "L'action attend une validation humaine.", reason="approval_required",
               service=service, action=action.name)
        return 2

    state.apply_action(service, action)
    report("action", f"Action exécutée : {action.label} sur {service}.", service=service, action=action.name)

    after = [probe("/service") for _ in range(SAMPLE_COUNT)]
    check = agent.diagnose_windows(*state.inspect_metrics())
    metrics_ok = recovered(diagnosis["hypotheses"][0]["score"], check)
    report("verification", "Trois mesures HTTP et trois minutes de métriques après l'action.",
           samples=after, threshold_ms=THRESHOLD_MS, http_ok=healthy(after), metrics_ok=metrics_ok,
           hypotheses=check["hypotheses"])
    if healthy(after) and metrics_ok:
        report("resolved", "Incident résolu : serveur rapide et métriques normales.", cause=cause)
        memory.remember(incident_id, cause, action.name)
        return 0

    # Une seule intervention automatique par incident. Le second diagnostic aide l'opérateur.
    report("diagnosis", "Nouvelle collecte après échec de la vérification", attempt=2,
           hypotheses=check["hypotheses"], probable_cause=check["root_cause"],
           http_ok=healthy(after), metrics_ok=metrics_ok)
    report("escalated", "Rétablissement non confirmé. Intervention humaine requise.", reason="verification_failed")
    return 2
