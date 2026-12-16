"""Entraîne et compare trois modèles de diagnostic, suit les expériences dans MLflow et sauvegarde le meilleur.

Chaque modèle candidat est évalué par validation croisée groupée par incident : tous les candidats
d'un même incident restent dans le même pli, ce qui évite qu'un incident serve à la fois à
l'apprentissage et à la validation. Le meilleur candidat est réentraîné sur tout le jeu
d'apprentissage puis sauvegardé dans `models/diagnostic.joblib`.
"""

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))

import joblib
import numpy as np
import pandas as pd
import sklearn
import yaml
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from incident_ml import feature_names, score_cases, summarize

ROOT = Path(__file__).resolve().parent
FEATURES = ROOT / "data" / "features"
MODEL_PATH = ROOT / "models" / "diagnostic.joblib"
METRICS_PATH = ROOT / "metrics" / "train.json"
EXPERIMENT = "incident-it-diagnostic-entraine"


def make_model(name: str, params: dict, seed: int):
    if name == "logreg":
        return make_pipeline(
            SimpleImputer(strategy="constant", fill_value=0.0, add_indicator=True), StandardScaler(),
            LogisticRegression(C=params["C"], class_weight="balanced", max_iter=3000, random_state=seed),
        )
    if name == "random_forest":
        return make_pipeline(
            SimpleImputer(strategy="constant", fill_value=0.0, add_indicator=True),
            RandomForestClassifier(n_estimators=params["n_estimators"], max_depth=params["max_depth"],
                                   min_samples_leaf=params["min_samples_leaf"], class_weight="balanced_subsample",
                                   n_jobs=-1, random_state=seed),
        )
    if name == "hist_gradient_boosting":
        return HistGradientBoostingClassifier(
            max_iter=params["max_iter"], learning_rate=params["learning_rate"],
            max_leaf_nodes=params["max_leaf_nodes"], l2_regularization=params["l2_regularization"],
            class_weight="balanced", random_state=seed,
        )
    raise ValueError(f"Modèle inconnu : {name}")


def cross_validate(model, table: pd.DataFrame, folds: int, min_confidence: float) -> dict:
    columns = feature_names()
    # Un incident et sa fenêtre saine partagent la fenêtre de référence : même pli.
    cases = table["case"].str.split("#").str[0].to_numpy()
    results = []
    for train_index, valid_index in GroupKFold(n_splits=folds).split(table, groups=cases):
        fitted = clone(model).fit(table.iloc[train_index][columns].to_numpy(dtype=float),
                                  table.iloc[train_index]["label"].to_numpy())
        results.append(score_cases(fitted, table.iloc[valid_index], min_confidence))
    return {f"cv_{key}": value for key, value in summarize(pd.concat(results)).items()}


def mlflow_or_none(enabled: bool):
    if not enabled:
        return None
    import mlflow

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", (ROOT / "var" / "mlruns").as_uri()))
    mlflow.set_experiment(EXPERIMENT)
    return mlflow


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--params", type=Path, default=ROOT / "params.yaml")
    parser.add_argument("--no-mlflow", action="store_true", help="N'enregistre pas les runs dans MLflow.")
    args = parser.parse_args(argv)
    params = yaml.safe_load(args.params.read_text(encoding="utf-8"))
    settings = params["train"]
    seed = settings["seed"]
    mlflow = mlflow_or_none(not args.no_mlflow)

    table = pd.read_parquet(FEATURES / "train.parquet")
    columns = feature_names()
    comparison = {}
    for name, model_params in settings["candidates"].items():
        model = make_model(name, model_params, seed)
        scores = cross_validate(model, table, settings["cv_folds"], params["guardrail"]["min_confidence"])
        comparison[name] = scores
        print(f"{name:<24} exact {scores['cv_exact_rate']:.3f}  service {scores['cv_service_rate']:.3f}  "
              f"top3 {scores['cv_service_top3_rate']:.3f}  type {scores['cv_fault_rate']:.3f}  "
              f"fausses alertes {scores.get('cv_false_alarm_rate', float('nan')):.3f}")
        if mlflow is not None:
            with mlflow.start_run(run_name=name):
                mlflow.log_params({"model": name, **model_params, "cv_folds": settings["cv_folds"],
                                   "window_seconds": params["features"]["window_seconds"],
                                   "train_cases": int(table.loc[~table["case"].str.contains("#"), "case"].nunique())})
                mlflow.log_metrics(scores)

    metric = settings["selection_metric"]
    # Égalité : on garde le modèle le plus simple, dans l'ordre de params.yaml.
    # Un modèle qui signale trop de pannes sur des périodes saines ne peut pas vérifier un rétablissement.
    limit = settings["max_cv_false_alarm_rate"]
    eligible = [name for name in comparison if comparison[name].get("cv_false_alarm_rate", 0.0) <= limit]
    if not eligible:
        parser.exit(1, f"Aucun modèle sous {limit:.0%} de fausses alertes en validation croisée.\n")
    best = max(eligible, key=lambda name: comparison[name][metric])
    final = make_model(best, settings["candidates"][best], seed)
    final.fit(table[columns].to_numpy(dtype=float), table["label"].to_numpy())

    version = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    metadata = {
        "version": version, "model": best, "params": settings["candidates"][best],
        "features": columns, "classes": [str(c) for c in final.classes_],
        "window_seconds": params["features"]["window_seconds"],
        "min_confidence": params["guardrail"]["min_confidence"],
        "train_cases": int(table.loc[~table["case"].str.contains("#"), "case"].nunique()), "train_suites": sorted(table["dataset"].unique()),
        "cv": comparison[best], "sklearn_version": sklearn.__version__, "dataset": "phamquiluan/RCAEval",
    }
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": final, "metadata": metadata}, MODEL_PATH, compress=3)
    METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)
    METRICS_PATH.write_text(json.dumps({"selected": best, "comparison": comparison}, indent=2) + "\n",
                            encoding="utf-8")
    if mlflow is not None:
        with mlflow.start_run(run_name=f"{best}-final"):
            mlflow.log_params({"model": best, **settings["candidates"][best], "selected": True})
            mlflow.log_metrics(comparison[best])
            mlflow.log_artifact(str(MODEL_PATH))
    print(f"Modèle retenu : {best} ({metric} = {comparison[best][metric]:.3f}) -> {MODEL_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
