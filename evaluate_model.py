"""Évalue l'agent entraîné sur les incidents Online Boutique tenus à l'écart et le compare aux règles.

Le jeu de test (répétitions 1 et 2 de RE2-OB) n'a servi ni à l'apprentissage ni au choix du modèle.
La comparaison rejoue aussi le diagnostic à base de règles (`diagnose_telemetry`, métriques seules)
sur les mêmes incidents. La commande échoue si les seuils de promotion de `params.yaml` ne sont
pas atteints : le modèle n'est alors pas livré.
"""

import argparse
import json
import os
from pathlib import Path

import joblib
import pandas as pd
import yaml

from incident_engine import TELEMETRY_METRICS, diagnose_telemetry
from incident_ml import score_cases, summarize

ROOT = Path(__file__).resolve().parent
FEATURES = ROOT / "data" / "features"
DATA_DIR = ROOT / "data" / "training" / "rcaeval"
MODEL_PATH = ROOT / "models" / "diagnostic.joblib"
METRICS_PATH = ROOT / "metrics" / "test.json"
PREDICTIONS_PATH = ROOT / "metrics" / "test_predictions.csv"
RULE_FAULTS = set(TELEMETRY_METRICS.values())


def rule_prediction(case: str) -> tuple[str | None, str | None]:
    folder = DATA_DIR / case
    metrics = pd.read_parquet(folder / "metrics.parquet")
    alert_time = int((folder / "inject_time.txt").read_text(encoding="ascii"))
    wanted = [c for c in metrics.columns if c.rpartition("_")[2] in TELEMETRY_METRICS]
    series = {c: metrics[c].astype(float).where(metrics[c].notna(), None).tolist() for c in wanted}
    findings = diagnose_telemetry(metrics["time"].tolist(), series, alert_time)
    return (findings[0].service, findings[0].fault) if findings else (None, None)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--params", type=Path, default=ROOT / "params.yaml")
    parser.add_argument("--no-mlflow", action="store_true")
    args = parser.parse_args(argv)
    params = yaml.safe_load(args.params.read_text(encoding="utf-8"))

    bundle = joblib.load(MODEL_PATH)
    metadata = bundle["metadata"]
    table = pd.read_parquet(FEATURES / "test.parquet")
    result = score_cases(bundle["model"], table, metadata["min_confidence"])

    healthy = result[result["healthy"]]
    result = result[~result["healthy"]].copy()
    rules = [rule_prediction(case) for case in result["case"]]
    result["rule_service"] = [service for service, _ in rules]
    result["rule_fault"] = [fault for _, fault in rules]
    result["rule_exact"] = ((result["rule_service"] == result["expected_service"])
                            & (result["rule_fault"] == result["expected_fault"]))
    comparable = result[result["expected_fault"].isin(RULE_FAULTS)]

    model_summary = summarize(pd.concat([result, healthy]))
    metrics = {
        "model": metadata["model"], "model_version": metadata["version"],
        **model_summary,
        "rules_exact_rate": float(result["rule_exact"].mean()),
        "comparable_cases": int(len(comparable)),
        "comparable_model_exact": int(comparable["exact"].sum()),
        "comparable_rules_exact": int(comparable["rule_exact"].sum()),
    }
    gate = params["promotion"]
    metrics["promoted"] = bool(model_summary["exact_rate"] >= gate["min_exact_rate"]
                               and model_summary.get("false_alarm_rate", 0.0) <= gate["max_false_alarm_rate"]
                               and model_summary["service_top3_rate"] >= gate["min_service_top3_rate"]
                               and metrics["comparable_model_exact"] >= metrics["comparable_rules_exact"])

    METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)
    METRICS_PATH.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    result.to_csv(PREDICTIONS_PATH, index=False)

    for row in result.itertuples():
        status = "OK" if row.exact else ("ABST" if row.abstained else "ECART")
        print(f"{status:<5} {row.case:<34} agent {row.predicted_service}/{row.predicted_fault} "
              f"({row.score:.2f})  règles {row.rule_service}/{row.rule_fault}")
    print(f"\nAgent entraîné : exact {model_summary['exact_rate']:.1%} | service {model_summary['service_rate']:.1%}"
          f" | top-3 {model_summary['service_top3_rate']:.1%} | type {model_summary['fault_rate']:.1%}"
          f" | abstentions {model_summary['abstention_rate']:.1%}"
          f" | fausses alertes {model_summary.get('false_alarm_rate', 0.0):.1%} sur {len(healthy)} fenêtres saines")
    print(f"Règles         : exact {metrics['rules_exact_rate']:.1%} sur les {len(result)} incidents")
    print(f"Sur les {len(comparable)} incidents cpu/mem/disk/delay : agent {metrics['comparable_model_exact']}"
          f" vs règles {metrics['comparable_rules_exact']}")

    if not args.no_mlflow:
        import mlflow

        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", (ROOT / "var" / "mlruns").as_uri()))
        mlflow.set_experiment("incident-it-diagnostic-entraine")
        with mlflow.start_run(run_name=f"test-{metadata['model']}"):
            mlflow.log_params({"model": metadata["model"], "model_version": metadata["version"],
                               "min_confidence": metadata["min_confidence"]})
            mlflow.log_metrics({k: float(v) for k, v in metrics.items() if isinstance(v, (int, float))})
            mlflow.set_tag("promoted", str(metrics["promoted"]))
            mlflow.log_artifact(str(PREDICTIONS_PATH))

    if not metrics["promoted"]:
        parser.exit(1, "Seuils de promotion non atteints : le modèle n'est pas livré.\n")
    print("Modèle promu.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
