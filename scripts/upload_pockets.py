"""
Upload data pockets to Azure Blob Storage with retries.
"""
from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from vizdash.azure_config import get_blob_service_client, AZURE_BLOB_POPULATION

POCKETS_BASE_DIR = _REPO / "data_pockets"
PROV_DIR = POCKETS_BASE_DIR / "province_pop"
SUMMARY_DIR = POCKETS_BASE_DIR / "summary"
HOME_DIR = POCKETS_BASE_DIR / "home"
PARETO_DIR = POCKETS_BASE_DIR / "pareto"

PROV_PREFIX = "Timor-Leste/pockets/province_pop"
SUMMARY_PREFIX = "Timor-Leste/pockets/summary"
HOME_PREFIX = "Timor-Leste/pockets/home"
PARETO_PREFIX = "Timor-Leste/pockets/pareto"


def upload_with_retry(blob_client, src: Path, max_retries: int = 5) -> bool:
    for attempt in range(1, max_retries + 1):
        try:
            _upload_blocked(blob_client, src)
            return True
        except Exception:
            if attempt == max_retries:
                return False
            time.sleep(attempt * 2)
    return False


def _upload_blocked(blob_client, src: Path, block_size: int = 1024 * 1024) -> None:
    block_ids: list[str] = []
    with open(src, "rb") as f:
        idx = 0
        while True:
            data = f.read(block_size)
            if not data:
                break
            block_id = base64.b64encode(f"block-{idx:06d}".encode()).decode()
            blob_client.stage_block(block_id=block_id, data=data)
            block_ids.append(block_id)
            idx += 1
    blob_client.commit_block_list(block_ids)


def main() -> int:
    if not PROV_DIR.exists():
        print(f"Missing pockets directory: {PROV_DIR}")
        return 1

    client = get_blob_service_client()
    failures = []
    def _upload_dir(path: Path, prefix: str, patterns: tuple[str, ...]):
        files = []
        for pat in patterns:
            files.extend(path.glob(pat))
        files = sorted({p for p in files if p.is_file()})
        print(f"Uploading {len(files)} files from {path} to {prefix}...", flush=True)
        for src in files:
            blob_name = f"{prefix}/{src.name}"
            blob_client = client.get_blob_client(container=AZURE_BLOB_POPULATION, blob=blob_name)
            print(f"Uploading {src.name}...", flush=True)
            ok = upload_with_retry(blob_client, src)
            status = "OK" if ok else "ERR"
            print(f"[{status}] {blob_name}", flush=True)
            if not ok:
                failures.append(src.name)

    _upload_dir(PROV_DIR, PROV_PREFIX, ("*.csv",))
    if SUMMARY_DIR.exists():
        _upload_dir(SUMMARY_DIR, SUMMARY_PREFIX, ("*.csv", "*.geojson"))
    if HOME_DIR.exists():
        _upload_dir(HOME_DIR, HOME_PREFIX, ("*.json", "*.geojson"))
    if PARETO_DIR.exists():
        _upload_dir(PARETO_DIR, PARETO_PREFIX, ("*.csv",))

    if failures:
        print("Failed uploads:", failures)
        return 2
    print("Upload complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
