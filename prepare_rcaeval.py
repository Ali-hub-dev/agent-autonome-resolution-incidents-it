"""Restaure la version exacte des fichiers RCAEval utilisée pour l'évaluation."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "data" / "rcaeval_manifest.json"
OUTPUT = ROOT / "data" / "evaluation" / "rcaeval"


def matches(content, description):
    return len(content) == description["bytes"] and hashlib.sha256(content).hexdigest() == description["sha256"]


def restore(base_url, name, description):
    destination = OUTPUT / name
    if destination.is_file() and matches(destination.read_bytes(), description):
        return False
    for attempt in range(3):
        try:
            with urlopen(f"{base_url}/{name}", timeout=30) as response:
                content = response.read(description["bytes"] + 1)
            break
        except (URLError, TimeoutError) as error:
            if attempt == 2 or (isinstance(error, HTTPError) and error.code < 500 and error.code != 429):
                raise
            sleep(attempt + 1)
    if not matches(content, description):
        raise ValueError(f"Empreinte RCAEval inattendue pour {name}.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    temporary.write_bytes(content)
    temporary.replace(destination)
    return True


def main():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    base_url = f"https://huggingface.co/datasets/phamquiluan/RCAEval/resolve/{manifest['revision']}"
    with ThreadPoolExecutor(max_workers=8) as pool:
        restored = list(pool.map(lambda item: restore(base_url, *item), manifest["files"].items()))
    print(f"{len(restored)} fichiers RCAEval vérifiés, {sum(restored)} téléchargés.")


if __name__ == "__main__":
    main()
