"""Télécharge depuis Hugging Face les cas RCAEval RE2 qui servent à entraîner l'agent de diagnostic.

Les trois systèmes de la série RE2 (Online Boutique, Sock Shop, Train Ticket) partagent le même
schéma de métriques. Seuls `metrics.parquet` et `inject_time.txt` sont récupérés : les traces
pèsent plus de 10 Mo par cas et ne sont pas utilisées par le modèle.

La révision du dépôt Hugging Face est épinglée. Au premier téléchargement, les empreintes SHA-256
sont écrites dans `data/training_manifest.json` ; les lancements suivants les vérifient.
"""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
CASE_INDEX = ROOT / "data" / "sample" / "rcaeval" / "cases.parquet"
MANIFEST = ROOT / "data" / "training_manifest.json"
OUTPUT = ROOT / "data" / "training" / "rcaeval"
REVISION = "8b6c06a7a15bcecdbf70b611a13b789c5925dc17"
SUITES = ("RE2-OB", "RE2-SS", "RE2-TT")
FILES = ("inject_time.txt", "metrics.parquet")


def digest(content: bytes) -> dict:
    return {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def download(url: str) -> bytes:
    for attempt in range(4):
        try:
            with urlopen(url, timeout=60) as response:
                return response.read()
        except (URLError, TimeoutError) as error:
            if attempt == 3 or (isinstance(error, HTTPError) and error.code < 500 and error.code != 429):
                raise
            sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def restore(base_url: str, name: str, expected: dict | None) -> tuple[str, dict, bool]:
    destination = OUTPUT / name
    if destination.is_file():
        content = destination.read_bytes()
        if expected is None or digest(content) == expected:
            return name, digest(content), False
    content = download(f"{base_url}/{name}")
    found = digest(content)
    if expected is not None and found != expected:
        raise ValueError(f"Empreinte RCAEval inattendue pour {name}.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    temporary.write_bytes(content)
    temporary.replace(destination)
    return name, found, True


def selected_cases(suites=SUITES) -> list[str]:
    import pyarrow.parquet as parquet

    rows = parquet.read_table(CASE_INDEX, columns=["case", "dataset"]).to_pylist()
    return sorted(row["case"] for row in rows if row["dataset"] in suites)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--suite", action="append", choices=SUITES,
                        help="Limite le téléchargement à une série (option répétable).")
    args = parser.parse_args(argv)

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.is_file() else {}
    if manifest and manifest.get("revision") != REVISION:
        parser.exit(1, "La révision du manifeste ne correspond pas à celle du script.\n")
    known = manifest.get("files", {})
    names = [f"{case}/{file}" for case in selected_cases(tuple(args.suite or SUITES)) for file in FILES]
    base_url = f"https://huggingface.co/datasets/phamquiluan/RCAEval/resolve/{REVISION}"

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda name: restore(base_url, name, known.get(name)), names))

    known.update({name: found for name, found, _ in results})
    MANIFEST.write_text(json.dumps({"revision": REVISION, "files": dict(sorted(known.items()))}, indent=1) + "\n",
                        encoding="utf-8")
    size = sum(found["bytes"] for _, found, _ in results)
    print(f"{len(results)} fichiers vérifiés ({size / 1e6:.1f} Mo), {sum(new for *_, new in results)} téléchargés.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
