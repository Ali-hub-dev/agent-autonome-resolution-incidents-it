"""Agent de diagnostic entraîné : extraction des features et inférence.

Chaque incident RCAEval est découpé en *candidats* : un candidat par service observé dans les
métriques. Pour chaque candidat, on compare la fenêtre qui précède l'alerte à celle qui la suit
(décalage robuste, ratio, variabilité) puis on situe le service par rapport aux autres services du
même incident (rang et écart au meilleur concurrent). Ces features ne dépendent pas du nom du
service : un modèle entraîné sur Sock Shop et Train Ticket peut diagnostiquer Online Boutique.

Le modèle classe chaque candidat parmi `none` (service sain) et les six types de panne. La cause
racine est le candidat dont la probabilité de panne est la plus forte ; le type de panne est la
classe la plus probable pour ce candidat.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

NONE = "none"
FAULTS = ("cpu", "mem", "disk", "delay", "loss", "socket")
CLASSES = (NONE, *FAULTS)
FAMILIES = ("cpu", "mem", "socket", "diskio", "workload", "latency-50", "latency-90", "error")
DEFAULT_WINDOW_SECONDS = 300
MIN_POINTS = 5
CLIP = 50.0


def _split(column: str) -> tuple[str, str]:
    service, _, family = column.rpartition("_")
    return service, family


def _window_stats(values: np.ndarray) -> tuple[float, float, float, float]:
    values = values[np.isfinite(values)]
    if values.size < MIN_POINTS:
        return (np.nan,) * 4
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    return median, mad, float(np.percentile(values, 90)), float(np.std(values))


def _shift(before: tuple, after: tuple) -> dict[str, float]:
    b_med, b_mad, b_p90, b_std = before
    a_med, _, a_p90, a_std = after
    if not np.isfinite(b_med) or not np.isfinite(a_med):
        return {"z": np.nan, "z90": np.nan, "ratio": np.nan, "vol": np.nan}
    scale = max(1.4826 * b_mad, 0.1 * abs(b_med), 1e-9)
    return {
        "z": float(np.clip((a_med - b_med) / scale, -CLIP, CLIP)),
        "z90": float(np.clip((a_p90 - b_p90) / scale, -CLIP, CLIP)),
        "ratio": float(np.log((abs(a_med) + 1e-6) / (abs(b_med) + 1e-6))),
        "vol": float(np.log((a_std + 1e-9) / (b_std + 1e-9))),
    }


def feature_names() -> list[str]:
    names = []
    for family in FAMILIES:
        names += [f"{family}_{kind}" for kind in ("z", "z90", "ratio", "vol", "gap", "rank")]
    return names + ["n_services_log"]


def extract_candidates(metrics: pd.DataFrame, alert_time: float,
                       window_seconds: int = DEFAULT_WINDOW_SECONDS) -> pd.DataFrame:
    """Return one row of features per service, indexed by service name."""
    if "time" not in metrics.columns:
        raise ValueError("Les métriques doivent contenir une colonne 'time'.")
    times = metrics["time"].to_numpy(dtype=float)
    before = (times >= alert_time - window_seconds) & (times < alert_time)
    after = (times >= alert_time) & (times < alert_time + window_seconds)
    return extract_from_windows(metrics[before], metrics[after])


def extract_from_windows(before: pd.DataFrame, after: pd.DataFrame) -> pd.DataFrame:
    """Same features, from an explicit reference window and an explicit observation window."""
    shifts: dict[str, dict[str, float]] = {}
    for column in before.columns:
        service, family = _split(column)
        if not service or family not in FAMILIES or column not in after.columns:
            continue
        reference = pd.to_numeric(before[column], errors="coerce").to_numpy(dtype=float)
        observed = pd.to_numeric(after[column], errors="coerce").to_numpy(dtype=float)
        shift = _shift(_window_stats(reference), _window_stats(observed))
        row = shifts.setdefault(service, {})
        for kind, value in shift.items():
            row[f"{family}_{kind}"] = value

    if not shifts:
        raise ValueError("Aucune métrique de service exploitable.")
    frame = pd.DataFrame.from_dict(shifts, orient="index")
    for family in FAMILIES:
        z = frame.get(f"{family}_z")
        if z is None:
            frame[f"{family}_gap"] = np.nan
            frame[f"{family}_rank"] = 1.0
            continue
        ordered = z.to_numpy(dtype=float)
        gaps = []
        for i in range(len(ordered)):
            others = np.delete(ordered, i)
            others = others[np.isfinite(others)]
            gaps.append(ordered[i] - others.max() if np.isfinite(ordered[i]) and others.size else np.nan)
        frame[f"{family}_gap"] = gaps
        # Un service sans cette métrique est classé dernier plutôt que laissé vide.
        frame[f"{family}_rank"] = z.rank(ascending=False, pct=True).fillna(1.0)
    frame["n_services_log"] = np.log(len(frame))
    frame.index.name = "service"
    return frame.reindex(columns=feature_names())


@dataclass(frozen=True)
class Hypothesis:
    service: str
    fault: str
    score: float
    fault_probability: float


def rank_hypotheses(model: Any, candidates: pd.DataFrame, top: int = 3) -> list[Hypothesis]:
    """Score candidates with a fitted classifier and return the most likely root causes."""
    probabilities = model.predict_proba(candidates.to_numpy(dtype=float))
    classes = list(model.classes_)
    none_index = classes.index(NONE)
    fault_indexes = [i for i, name in enumerate(classes) if name != NONE]
    scores = 1.0 - probabilities[:, none_index]
    order = np.argsort(-scores, kind="stable")[:top]
    hypotheses = []
    for i in order:
        best = max(fault_indexes, key=lambda j: probabilities[i, j])
        fault_mass = probabilities[i, fault_indexes].sum()
        hypotheses.append(Hypothesis(
            service=str(candidates.index[i]), fault=classes[best], score=float(scores[i]),
            fault_probability=float(probabilities[i, best] / fault_mass) if fault_mass > 0 else 0.0,
        ))
    return hypotheses


def score_cases(model: Any, table: pd.DataFrame, min_confidence: float = 0.0) -> pd.DataFrame:
    """Diagnose every case of a feature table and compare with the expected label."""
    columns = feature_names()
    rows = []
    for case, group in table.groupby("case", sort=True):
        candidates = group.set_index("service")[columns]
        hypotheses = rank_hypotheses(model, candidates, top=3)
        positives = group[group["label"] != NONE]
        leader = hypotheses[0]
        row = {"case": case, "dataset": group["dataset"].iloc[0], "healthy": positives.empty,
               "predicted_service": leader.service, "predicted_fault": leader.fault, "score": leader.score,
               "abstained": leader.score < min_confidence}
        if positives.empty:
            row.update(expected_service=None, expected_fault=None, service_ok=False, service_top3=False,
                       fault_ok=False)
        else:
            truth = positives.iloc[0]
            row.update(expected_service=truth["service"], expected_fault=truth["label"],
                       service_ok=leader.service == truth["service"],
                       service_top3=truth["service"] in [h.service for h in hypotheses],
                       fault_ok=leader.fault == truth["label"])
        rows.append(row)
    result = pd.DataFrame(rows)
    result["exact"] = result["service_ok"] & result["fault_ok"]
    return result


def summarize(result: pd.DataFrame) -> dict[str, float]:
    """Incident metrics, plus the false alarm rate on healthy windows when the table has some."""
    healthy = result[result["healthy"]]
    result = result[~result["healthy"]]
    accepted = result[~result["abstained"]]
    summary = {
        "cases": int(len(result)),
        "exact_rate": float(result["exact"].mean()),
        "service_rate": float(result["service_ok"].mean()),
        "service_top3_rate": float(result["service_top3"].mean()),
        "fault_rate": float(result["fault_ok"].mean()),
        "abstention_rate": float(result["abstained"].mean()),
        "precision_when_confident": float(accepted["exact"].mean()) if len(accepted) else 0.0,
    }
    if len(healthy):
        summary["healthy_windows"] = int(len(healthy))
        summary["false_alarm_rate"] = float((~healthy["abstained"]).mean())
    for fault in FAULTS:
        subset = result[result["expected_fault"] == fault]
        if len(subset):
            summary[f"exact_rate_{fault}"] = float(subset["exact"].mean())
    return summary


def read_case(folder: Path) -> tuple[pd.DataFrame, int]:
    metrics = pd.read_parquet(folder / "metrics.parquet")
    alert_time = int((folder / "inject_time.txt").read_text(encoding="ascii").strip())
    return metrics, alert_time


def healthy_windows(metrics: pd.DataFrame, alert_time: float,
                    window_seconds: int = DEFAULT_WINDOW_SECONDS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Two normal windows recorded before the fault: the usual reference and an earlier one."""
    times = metrics["time"].to_numpy(dtype=float)
    reference = metrics[(times >= alert_time - window_seconds) & (times < alert_time)]
    earlier = metrics[(times >= alert_time - 720) & (times < alert_time - 720 + window_seconds)]
    return reference, earlier


def build_dataset(cases: Iterable[dict], data_dir: Path, window_seconds: int = DEFAULT_WINDOW_SECONDS,
                  include_healthy: bool = False) -> pd.DataFrame:
    """Stack candidate features of several cases with their label and case identifier.

    With `include_healthy`, each incident also yields a healthy example: two normal windows recorded
    before the fault, where every service is labelled `none`. The model then learns what "nothing is
    wrong" looks like, which the verification after an action relies on.
    """
    frames = []
    for row in cases:
        metrics, alert_time = read_case(data_dir / row["case"])
        candidates = extract_candidates(metrics, alert_time, window_seconds)
        if row["root_cause_service"] not in candidates.index:
            raise ValueError(f"{row['case']} : service racine absent des métriques.")
        labels = np.where(candidates.index == row["root_cause_service"], row["fault"], NONE)
        examples = [(row["case"], candidates, labels)]
        if include_healthy:
            normal = extract_from_windows(*healthy_windows(metrics, alert_time, window_seconds))
            examples.append((f"{row['case']}#sain", normal, np.full(len(normal), NONE)))
        for case, features, label in examples:
            frame = features.reset_index()
            frame.insert(0, "case", case)
            frame.insert(1, "dataset", row["dataset"])
            frame["label"] = label
            frames.append(frame)
    return pd.concat(frames, ignore_index=True)


class DiagnosticAgent:
    """Wrapper loaded by the API: trained model, metadata and abstention guardrail."""

    def __init__(self, bundle: dict):
        self.model = bundle["model"]
        self.metadata = bundle["metadata"]
        self.window_seconds = int(self.metadata["window_seconds"])
        self.min_confidence = float(self.metadata["min_confidence"])

    @classmethod
    def load(cls, path: Path) -> "DiagnosticAgent":
        import joblib

        return cls(joblib.load(path))

    def diagnose(self, metrics: pd.DataFrame, alert_time: float) -> dict:
        return self._decide(extract_candidates(metrics, alert_time, self.window_seconds))

    def diagnose_windows(self, before: pd.DataFrame, after: pd.DataFrame) -> dict:
        return self._decide(extract_from_windows(before, after))

    def _decide(self, candidates: pd.DataFrame) -> dict:
        hypotheses = rank_hypotheses(self.model, candidates)
        leader = hypotheses[0]
        confident = leader.score >= self.min_confidence
        return {
            "decision": "diagnosis" if confident else "escalated",
            "reason": None if confident else "low_confidence",
            "root_cause": {"service": leader.service, "fault": leader.fault} if confident else None,
            "hypotheses": [asdict(h) for h in hypotheses],
            "candidates": int(len(candidates)),
            "min_confidence": self.min_confidence,
            "model_version": self.metadata["version"],
        }
