"""Mesure la boucle complète de l'agent entraîné (diagnostic, action, vérification) sur les 60 incidents de test.

Trois mesures :
1. Bout en bout : l'agent décide seul, avec l'autorisation d'agir.
2. Contrôle « bonne action » : on applique l'action juste ; la vérification doit conclure au rétablissement.
3. Contrôle « mauvaise action » : on applique une action d'un autre type sur le bon service ;
   la vérification doit voir que la panne persiste. Une erreur ici serait une fausse résolution.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from incident_engine import IncidentMemory
from incident_ml import DiagnosticAgent, FAULTS
from remediation import (
    ACTIONS, VERIFICATION_DELAY_SECONDS, VERIFICATION_SECONDS, ReplayEnvironment, recovered, run_trained_incident,
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data" / "training" / "rcaeval"
CASE_INDEX = ROOT / "data" / "sample" / "rcaeval" / "cases.parquet"
MODEL_PATH = ROOT / "models" / "diagnostic.joblib"
OUTPUT = ROOT / "metrics" / "remediation.json"


def verify(agent, env, service, action):
    initial = agent.diagnose_windows(env.reference_window(), env.incident_window())["hypotheses"][0]["score"]
    env.apply(service, action)
    after = env.observe(VERIFICATION_DELAY_SECONDS, VERIFICATION_SECONDS)
    return recovered(initial, agent.diagnose_windows(env.reference_window(), after))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--min-resolved", type=float, default=0.75,
                        help="Taux minimal d'incidents résolus et vérifiés de bout en bout.")
    args = parser.parse_args(argv)

    agent = DiagnosticAgent.load(MODEL_PATH)
    index = pd.read_parquet(CASE_INDEX)
    cases = index[(index["dataset"] == "RE2-OB") & index["repetition"].isin([1, 2])].sort_values("case")
    outcomes, reasons = Counter(), Counter()
    true_recovery = false_resolution = wrong_correct_action = 0
    with TemporaryDirectory() as folder:
        memory = IncidentMemory(Path(folder) / "memory.sqlite3")
        for row in cases.itertuples():
            folder_path = DATA_DIR / row.case
            events = []

            def report(event, message, **details):
                events.append((event, details))

            env = ReplayEnvironment.from_case(folder_path, row.root_cause_service, row.fault)
            run_trained_incident(row.case, agent, env, memory, report, allow_remediation=True)
            final, details = events[-1]
            outcomes[final] += 1
            if final == "escalated":
                reasons[details["reason"]] += 1
            acted = [d for e, d in events if e == "action"]
            if acted and (acted[0]["service"], acted[0]["action"]) != (row.root_cause_service,
                                                                        ACTIONS[row.fault].name):
                wrong_correct_action += final == "resolved"  # impossible si la vérification est fiable

            right = ReplayEnvironment.from_case(folder_path, row.root_cause_service, row.fault)
            true_recovery += verify(agent, right, row.root_cause_service, ACTIONS[row.fault])
            other = next(f for f in FAULTS if f != row.fault)
            wrong = ReplayEnvironment.from_case(folder_path, row.root_cause_service, row.fault)
            false_resolution += verify(agent, wrong, row.root_cause_service, ACTIONS[other])
            status = final.upper() if final == "resolved" else f"{final}:{details.get('reason')}"
            print(f"{status:<32} {row.case}")

    total = len(cases)
    metrics = {
        "cases": total,
        "resolved_rate": outcomes["resolved"] / total,
        "escalated_rate": outcomes["escalated"] / total,
        **{f"escalated_{reason}": count for reason, count in sorted(reasons.items())},
        "resolved_with_wrong_action": wrong_correct_action,
        "verification_detects_recovery_rate": true_recovery / total,
        "verification_false_resolution_rate": false_resolution / total,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    print(f"\nRésolus et vérifiés : {outcomes['resolved']}/{total} | escaladés : {outcomes['escalated']}/{total} "
          f"{dict(reasons)}")
    print(f"Vérification après la bonne action : rétablissement reconnu {true_recovery}/{total}")
    print(f"Vérification après une mauvaise action : fausse résolution {false_resolution}/{total}")
    if metrics["resolved_rate"] < args.min_resolved or wrong_correct_action or false_resolution:
        parser.exit(1, "Seuil de remédiation non atteint ou fausse résolution détectée.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
