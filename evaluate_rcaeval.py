"""Évalue le diagnostic hors ligne sur les 20 incidents RCAEval sélectionnés."""

import argparse
import json
import os
from collections import Counter
from pathlib import Path

from incident_engine import (
    ANOMALY_THRESHOLD, MIN_LATENCY_GAP_RATIO, MIN_LOG_ENTRIES, MIN_TELEMETRY_POINTS,
    TELEMETRY_METRICS, TELEMETRY_WINDOW_SECONDS, corroborate_with_logs, diagnose_telemetry, summarize_log_activity,
)


PROJECT = Path(__file__).resolve().parent
CASE_INDEX = PROJECT / "data/sample/rcaeval/cases.parquet"
EVALUATION_DATA = PROJECT / "data/evaluation/rcaeval"
FAULTS = ("cpu", "mem", "disk", "delay")


def track_experiment(mlflow, repetition, metrics_only, metrics, output):
    tracking_dir = PROJECT / "var" / "mlruns"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", tracking_dir.as_uri()))
    mlflow.set_experiment("incident-it-rcaeval")
    mode = "metriques" if metrics_only else "metriques-logs"
    with mlflow.start_run(run_name=f"re2-ob-{repetition}-{mode}") as run:
        manifest = PROJECT / "data" / "rcaeval_manifest.json"
        revision = json.loads(manifest.read_text(encoding="utf-8"))["revision"]
        mlflow.log_params({
            "suite": "RE2-OB", "dataset_revision": revision, "repetition": repetition, "mode": mode,
            "window_seconds": TELEMETRY_WINDOW_SECONDS, "anomaly_threshold": ANOMALY_THRESHOLD,
            "min_telemetry_points": MIN_TELEMETRY_POINTS, "latency_gap_ratio": MIN_LATENCY_GAP_RATIO,
            "min_log_entries": MIN_LOG_ENTRIES,
        })
        mlflow.log_metrics(metrics)
        if output is not None:
            mlflow.log_artifact(str(output))
        print(f"Expérience MLflow enregistrée {run.info.run_id}")


def replay(folder, parquet, alert_time):
    metrics_path = folder / "metrics.parquet"
    columns = parquet.read_schema(metrics_path).names
    wanted = [name for name in columns if name.rpartition("_")[2] in TELEMETRY_METRICS]
    series = parquet.read_table(metrics_path, columns=["time", *wanted]).to_pydict()
    timestamps = series.pop("time")
    return diagnose_telemetry(timestamps, series, alert_time)


def read_log_activity(folder, parquet, alert_time):
    columns = ["timestamp", "container_name", "message"]
    series = parquet.read_table(folder / "logs.parquet", columns=columns).to_pydict()
    return summarize_log_activity(zip(*(series[name] for name in columns)), alert_time)


def prediction(findings):
    return (findings[0].service, findings[0].fault) if findings else (None, None)


def format_prediction(diagnosis):
    return "/".join(diagnosis) if diagnosis[0] is not None else "abstention"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=int, choices=range(1, 21), metavar="1..20",
                        help="Affiche les indices du cas portant ce numéro dans le tableau complet.")
    parser.add_argument("--metrics-only", action="store_true", help="Rejoue le diagnostic sans ouvrir les logs.")
    parser.add_argument("--repetition", type=int, choices=(1, 2), default=1,
                        help="1 pour les cas de mise au point ou 2 pour les cas de confirmation.")
    parser.add_argument("--min-exact", type=int, choices=range(21), metavar="0..20",
                        help="Échoue si le nombre de diagnostics complets est inférieur au minimum.")
    parser.add_argument("--output", type=Path, help="Enregistre les métriques complètes en JSON.")
    parser.add_argument("--track-mlflow", action="store_true", help="Enregistre l'expérience dans MLflow.")
    args = parser.parse_args()
    if args.case is not None and (args.min_exact is not None or args.output or args.track_mlflow):
        parser.error("--min-exact, --output et --track-mlflow s’appliquent à l’évaluation complète.")
    try:
        import pyarrow.parquet as parquet
    except ModuleNotFoundError:
        parser.exit(1, "Installe PyArrow avec python -m pip install pyarrow.\n")
    if args.track_mlflow:
        try:
            import mlflow
        except ModuleNotFoundError:
            parser.exit(1, "Installe les outils MLOps avec python -m pip install -r requirements-mlops.txt.\n")

    index = parquet.read_table(CASE_INDEX).to_pylist()
    cases = sorted(
        (row for row in index if row["dataset"] == "RE2-OB" and row["repetition"] == args.repetition
         and row["fault"] in FAULTS),
        key=lambda row: row["case"],
    )
    if len(cases) != 20:
        parser.exit(1, "L'index ne contient pas les 20 cas attendus.\n")
    selected = list(enumerate(cases, start=1))
    if args.case is not None:
        selected = [selected[args.case - 1]]

    service_hits = fault_hits = exact_hits = abstentions = 0
    baseline_hits = improvements = regressions = 0
    hits_by_fault = Counter()
    for number, row in selected:
        folder = EVALUATION_DATA / row["case"]
        try:
            # L'heure d'injection est rejouée comme heure d'alerte pour les deux modes.
            alert_time = int((folder / "inject_time.txt").read_text(encoding="ascii"))
            baseline = replay(folder, parquet, alert_time)
            activity = {} if args.metrics_only else read_log_activity(folder, parquet, alert_time)
        except FileNotFoundError as error:
            parser.exit(1, f"Fichier requis manquant — {error.filename or error}.\n")

        findings = corroborate_with_logs(baseline, activity)
        expected = row["root_cause_service"], row["fault"]
        original = prediction(baseline)
        predicted = prediction(findings)
        exact = predicted == expected
        baseline_hits += original == expected
        improvements += exact and original != expected
        regressions += not exact and original == expected
        service_hits += predicted[0] == expected[0]
        fault_hits += predicted[1] == expected[1]
        exact_hits += exact
        abstentions += not findings
        hits_by_fault[expected[1]] += exact
        label = format_prediction(predicted)
        status = "OK" if exact else "ECART"
        comparison = f"  |  mesures seules {format_prediction(original)}" if predicted != original else ""
        print(f"{number:02d} {status:<5}  attendu {'/'.join(expected):<31}  agent {label}{comparison}")

        if args.case is not None:
            print(f"Cas RCAEval {row['case']}")
            for finding in findings[:3]:
                log_counts = activity.get(finding.service)
                support = f"  logs {log_counts[0]} -> {log_counts[1]}" if log_counts else ""
                print(f"  {finding.metric:<40} {finding.before:.4g} -> {finding.after:.4g}"
                      f"  score métrique {finding.score:.2f}{support}")

    if args.case is None:
        metrics = {
            "cases": len(cases), "service_exact": service_hits, "fault_exact": fault_hits,
            "exact": exact_hits, "exact_rate": exact_hits / len(cases), "abstentions": abstentions,
            "baseline_exact": baseline_hits, "improvements": improvements, "regressions": regressions,
            **{f"exact_{kind}": hits_by_fault[kind] for kind in FAULTS},
        }
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
        if args.track_mlflow:
            track_experiment(mlflow, args.repetition, args.metrics_only, metrics, args.output)
        print(f"\nService exact {service_hits}/20 | Type exact {fault_hits}/20 | Les deux {exact_hits}/20")
        print(f"Abstentions {abstentions}/20")
        print("Par type (service et type exacts) " + " | ".join(f"{kind} {hits_by_fault[kind]}/5" for kind in FAULTS))
        if not args.metrics_only:
            print(f"Comparaison exacte {baseline_hits}/20 sans logs -> {exact_hits}/20 avec logs")
            print(f"Cas corrigés {improvements} | Cas dégradés {regressions}")
    if args.min_exact is not None and exact_hits < args.min_exact:
        parser.exit(1, f"Seuil de non-régression manqué ({exact_hits}/{args.min_exact}).\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
