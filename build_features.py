"""Construit les tables de features d'apprentissage et de test à partir des cas RCAEval téléchargés."""

import argparse
import json
from pathlib import Path

import pandas as pd
import yaml

from incident_ml import build_dataset

ROOT = Path(__file__).resolve().parent
CASE_INDEX = ROOT / "data" / "sample" / "rcaeval" / "cases.parquet"
DATA_DIR = ROOT / "data" / "training" / "rcaeval"
OUTPUT = ROOT / "data" / "features"


def split_cases(index: pd.DataFrame, params: dict) -> tuple[list[dict], list[dict]]:
    data = params["data"]
    ob = index["dataset"] == "RE2-OB"
    train = index[index["dataset"].isin(data["train_suites"])
                  | (ob & index["repetition"].isin(data["train_ob_repetitions"]))]
    test = index[ob & index["repetition"].isin(data["test_ob_repetitions"])]
    overlap = set(train["case"]) & set(test["case"])
    if overlap:
        raise ValueError(f"Fuite entre apprentissage et test : {sorted(overlap)[:3]}")
    columns = ["case", "dataset", "root_cause_service", "fault", "repetition"]
    return (train.sort_values("case")[columns].to_dict("records"),
            test.sort_values("case")[columns].to_dict("records"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--params", type=Path, default=ROOT / "params.yaml")
    args = parser.parse_args(argv)
    params = yaml.safe_load(args.params.read_text(encoding="utf-8"))
    window = params["features"]["window_seconds"]

    index = pd.read_parquet(CASE_INDEX)
    train_cases, test_cases = split_cases(index, params)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name, cases in (("train", train_cases), ("test", test_cases)):
        table = build_dataset(cases, DATA_DIR, window, params["features"]["healthy_examples"])
        table.to_parquet(OUTPUT / f"{name}.parquet", index=False)
        summary[name] = {"cases": len(cases), "examples": int(table["case"].nunique()), "candidates": len(table),
                         "suites": table.groupby("dataset")["case"].nunique().to_dict()}
        print(f"{name}: {len(cases)} incidents, {len(table)} candidats")
    (OUTPUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
