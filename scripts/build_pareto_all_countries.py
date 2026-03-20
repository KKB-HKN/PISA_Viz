"""
Build pareto pockets for all countries from blob data and upload to population-data.

Sources (in order):
1. reporting-data: {country}/{province}/..._facility_coverage.csv → normalize and merge per province.
2. Fallback: province_mode_threshold_stats from population-data → one point per threshold
   (plus baseline 0,0) so the app can show at least current state.

Output: population-data {country}/pockets/pareto/{province}.csv with columns:
  province, profile, range_type, range_value, num_facilities, coverage_pct, hosp_ids, locations, country
"""
from __future__ import annotations

import os
import re
import sys
from io import BytesIO
from pathlib import Path

import pandas as pd

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from vizdash.azure_config import (
    AZURE_BLOB_POPULATION,
    AZURE_BLOB_REPORTING,
    get_blob_service_client,
    list_blob_names,
    read_blob_as_bytes,
    read_csv_from_blob,
)

OUT_DIR = _REPO / "data_pockets"
PROFILE_MAP = {
    "driving-car": "driving",
    "car": "driving",
    "drive": "driving",
    "foot": "walking",
    "foot-walking": "walking",
    "pedestrian": "walking",
}


def _read_blob_bytes(container: str, blob: str, timeout: int = 600) -> bytes:
    return read_blob_as_bytes(container, blob, timeout=timeout)


def _safe_print(s: str) -> None:
    """Print safely on Windows when console encoding cannot represent Unicode."""
    import sys
    try:
        print(s)
    except UnicodeEncodeError:
        print(s.encode(getattr(sys.stdout, "encoding") or "utf-8", errors="replace").decode(getattr(sys.stdout, "encoding") or "utf-8"))


def _parse_hosp_ids(value) -> list:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return []
    if isinstance(value, (list, tuple)):
        return [int(x) for x in value if str(x).isdigit()]
    s = str(value)
    return [int(v) for v in re.findall(r"\d+", s)]


def _norm_facility_coverage(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize reporting facility_coverage CSV to app format (same as build_pockets_blob)."""
    cols = {c.lower().strip(): c for c in df.columns}
    col_prov = cols.get("admin_area") or cols.get("province") or cols.get("name_1") or cols.get("adm1_en")
    col_prof = cols.get("profile") or cols.get("mode") or cols.get("transport")
    col_rtyp = cols.get("range_type") or cols.get("type") or cols.get("metric")
    col_rval = cols.get("range_value") or cols.get("value") or cols.get("range")
    col_nf = cols.get("num_facilities") or cols.get("facilities") or cols.get("n_facilities")
    col_pct = cols.get("coverage_pct") or cols.get("coverage_percent") or cols.get("coverage_percentage")
    col_hids = cols.get("hosp_ids") or cols.get("hospital_ids") or cols.get("ids")

    missing = [
        name for name, col in {
            "province": col_prov,
            "profile": col_prof,
            "range_type": col_rtyp,
            "range_value": col_rval,
            "num_facilities": col_nf,
            "coverage_pct": col_pct,
        }.items() if col is None
    ]
    if missing:
        raise ValueError(f"Coverage CSV missing columns: {missing}")

    out = df.rename(columns={
        col_prov: "province",
        col_prof: "profile",
        col_rtyp: "range_type",
        col_rval: "range_value",
        col_nf: "num_facilities",
        col_pct: "coverage_pct",
        **({col_hids: "hosp_ids"} if col_hids else {}),
    }).copy()

    out["province"] = out["province"].astype(str).str.strip()
    out["profile"] = out["profile"].astype(str).str.strip().str.lower().replace(PROFILE_MAP)
    out["range_type"] = out["range_type"].astype(str).str.strip().str.lower()
    out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
    out["num_facilities"] = pd.to_numeric(out["num_facilities"], errors="coerce").fillna(0).astype(int)
    out["coverage_pct"] = pd.to_numeric(out["coverage_pct"], errors="coerce")
    if "hosp_ids" not in out.columns:
        out["hosp_ids"] = [[] for _ in range(len(out))]
    else:
        out["hosp_ids"] = out["hosp_ids"].apply(
            lambda v: _parse_hosp_ids(v) if isinstance(v, (list, tuple)) else _parse_hosp_ids(v)
        )
    out["locations"] = [[] for _ in range(len(out))]
    if "country" not in out.columns:
        out["country"] = ""
    out.dropna(subset=["province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct"], inplace=True)
    return out


def _pockets_prefix(country: str) -> str:
    return f"{country}/pockets"


def _list_countries_with_summary() -> list[str]:
    """Countries that have at least summary pocket (so we can build or add pareto)."""
    names = list_blob_names(AZURE_BLOB_POPULATION, "")
    prefixes = set()
    for n in names:
        if "/" not in n:
            continue
        prefix = n.split("/", 1)[0]
        if f"{prefix}/pockets/summary/" in n or n.startswith(f"{prefix}/pockets/summary/"):
            prefixes.add(prefix)
    return sorted(prefixes)


def build_pareto_from_reporting(country: str) -> dict[str, pd.DataFrame]:
    """
    Gather all reporting-data facility_coverage CSVs for this country, normalize,
    and return a dict province -> DataFrame (all rows for that province).
    """
    names = [
        n for n in list_blob_names(AZURE_BLOB_REPORTING, f"{country}/")
        if n.lower().endswith("_facility_coverage.csv")
    ]
    by_province: dict[str, list[pd.DataFrame]] = {}
    for name in names:
        try:
            data = _read_blob_bytes(AZURE_BLOB_REPORTING, name, timeout=300)
            df = pd.read_csv(BytesIO(data))
            df = _norm_facility_coverage(df)
            if df.empty:
                continue
            df["country"] = country
            for prov in df["province"].unique():
                prov = str(prov).strip()
                by_province.setdefault(prov, []).append(df[df["province"] == prov].copy())
        except Exception as e:
            try:
                print(f"    Skip {name}: {e}")
            except UnicodeEncodeError:
                print(f"    Skip (blob name or error has non-ASCII): {name!r} -> {type(e).__name__}")
            continue

    out = {}
    for prov, frames in by_province.items():
        out[prov] = pd.concat(frames, ignore_index=True).drop_duplicates(
            subset=["profile", "range_type", "range_value", "num_facilities"]
        ).sort_values(["profile", "range_type", "range_value", "num_facilities"])
    return out


def build_pareto_from_pmts(country: str) -> dict[str, pd.DataFrame]:
    """
    Build synthetic pareto from province_mode_threshold_stats: one point per threshold
    (num_facilities=facility_count, coverage_pct=access_pct) plus baseline (0, 0).
    """
    try:
        df = read_csv_from_blob(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_mode_threshold_stats.csv")
    except Exception as e:
        print(f"    No PMTS for {country}: {e}")
        return {}

    need = {"province", "profile", "range_type", "range_value", "pop_with_access", "pop_without_access", "total", "access_pct", "facility_count"}
    if not need.issubset(set(df.columns)):
        print(f"    PMTS missing columns: {need - set(df.columns)}")
        return {}

    df["province"] = df["province"].astype(str).str.strip()
    df["profile"] = df["profile"].astype(str).str.strip().str.lower()
    df["range_type"] = df["range_type"].astype(str).str.strip().str.lower()
    df["range_value"] = pd.to_numeric(df["range_value"], errors="coerce")
    df["facility_count"] = pd.to_numeric(df["facility_count"], errors="coerce").fillna(0).astype(int)
    df["access_pct"] = pd.to_numeric(df["access_pct"], errors="coerce").fillna(0)
    df = df.dropna(subset=["province", "profile", "range_type", "range_value"])

    out = {}
    for prov, grp in df.groupby("province"):
        rows = []
        for _, r in grp.iterrows():
            nf = int(r["facility_count"])
            pct = float(r["access_pct"])
            rtyp = r["range_type"]
            rval = float(r["range_value"])
            prof = r["profile"]
            # Baseline (0, 0) so curve has at least two points
            rows.append({
                "province": prov,
                "profile": prof,
                "range_type": rtyp,
                "range_value": rval,
                "num_facilities": 0,
                "coverage_pct": 0.0,
                "hosp_ids": [],
                "locations": [],
                "country": country,
            })
            rows.append({
                "province": prov,
                "profile": prof,
                "range_type": rtyp,
                "range_value": rval,
                "num_facilities": nf,
                "coverage_pct": pct,
                "hosp_ids": [],
                "locations": [],
                "country": country,
            })
        out[prov] = pd.DataFrame(rows).drop_duplicates(
            subset=["profile", "range_type", "range_value", "num_facilities"]
        ).sort_values(["profile", "range_type", "range_value", "num_facilities"])
    return out


def ensure_pareto_columns(df: pd.DataFrame, country: str) -> pd.DataFrame:
    """Ensure all columns expected by the app are present."""
    want = ["num_facilities", "coverage_pct", "hosp_ids", "country", "province", "range_type", "range_value", "profile", "locations"]
    df = df.copy()
    if "country" not in df.columns or df["country"].isna().all():
        df["country"] = country
    if "hosp_ids" not in df.columns:
        df["hosp_ids"] = [[] for _ in range(len(df))]
    if "locations" not in df.columns:
        df["locations"] = [[] for _ in range(len(df))]
    for col in want:
        if col not in df.columns:
            df[col] = [] if col in ("hosp_ids", "locations") else ""
    return df[[c for c in want if c in df.columns]]


def write_pareto_locally(country: str, by_province: dict[str, pd.DataFrame]) -> list[Path]:
    pareto_dir = OUT_DIR / country / "pareto"
    pareto_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for prov, df in by_province.items():
        if df.empty:
            continue
        df = ensure_pareto_columns(df, country)
        # Use province name as filename so app's _normalize_province_key(province) finds it
        name = str(prov).strip().replace("/", "_").replace("\\", "_") or "unknown"
        path = pareto_dir / f"{name}.csv"
        df.to_csv(path, index=False)
        paths.append(path)
    return paths


def upload_pareto_folder(country: str, folder: Path) -> int:
    client = get_blob_service_client()
    count = 0
    for path in sorted(folder.glob("*.csv")):
        blob_name = f"{country}/pockets/pareto/{path.name}"
        blob_client = client.get_blob_client(container=AZURE_BLOB_POPULATION, blob=blob_name)
        try:
            with open(path, "rb") as f:
                blob_client.upload_blob(f, overwrite=True, timeout=300)
            _safe_print(f"  Uploaded {blob_name}")
            count += 1
        except Exception as e:
            _safe_print(f"  FAILED {blob_name}: {e}")
    return count


def main() -> int:
    upload = os.getenv("UPLOAD", "1") == "1"
    countries_env = os.getenv("COUNTRIES", "").strip()
    if countries_env:
        countries = [c.strip() for c in countries_env.split(",") if c.strip()]
    else:
        countries = _list_countries_with_summary()

    print(f"Building pareto pockets for {len(countries)} countries (upload={upload})...")
    total_files = 0
    for country in countries:
        print(f"\n[{country}]")
        by_province = build_pareto_from_reporting(country)
        if not by_province:
            print("  No reporting facility_coverage; building from PMTS...")
            by_province = build_pareto_from_pmts(country)
        if not by_province:
            print("  No pareto data (no reporting CSVs and no PMTS). Skip.")
            continue
        paths = write_pareto_locally(country, by_province)
        print(f"  Wrote {len(paths)} pareto CSV(s) locally.")
        if upload and paths:
            n = upload_pareto_folder(country, OUT_DIR / country / "pareto")
            total_files += n
    print(f"\nDone. Total uploaded: {total_files}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
