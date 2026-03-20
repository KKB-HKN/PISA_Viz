"""
Build viz_precomputed/global.json from existing blob data and upload to blob.
Run this periodically (e.g. after data pipeline updates) so the viz app uses
one blob read for world stats and country list instead of N reads.

Requires: Azure credentials (env or azure_config). Writes to container
AZURE_BLOB_POPULATION at path viz_precomputed/global.json.

Usage:
  python build_precomputed_global.py
"""
from pathlib import Path
import sys
_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import json
import os
import sys
from io import BytesIO

# Quiet blob reads (optional)
os.environ["PREFER_AZURE_BLOB"] = "1"

try:
    import pandas as pd
    from vizdash.azure_config import (
        USE_AZURE_BLOB,
        AZURE_BLOB_POPULATION,
        AZURE_BLOB_BOUNDARIES,
        list_blob_names,
        read_blob_as_bytes,
        read_csv_from_blob,
        get_blob_service_client,
    )
except Exception as e:
    print(f"Error importing azure_config: {e}")
    sys.exit(1)

if not USE_AZURE_BLOB:
    print("Azure blob not configured. Set AZURE_STORAGE_ACCOUNT_NAME and AZURE_STORAGE_ACCOUNT_KEY.")
    sys.exit(1)

PRECOMPUTED_PATH = "viz_precomputed/global.json"


def main():
    # 1) List countries from population container (prefixes like "Timor-Leste/")
    countries_set = set()
    try:
        for name in list_blob_names(AZURE_BLOB_POPULATION, ""):
            if "/" in name:
                top = name.split("/", 1)[0]
                if top.lower() != "viz_precomputed":
                    countries_set.add(top)
    except Exception as e:
        print(f"Could not list population container: {e}")
    try:
        for name in list_blob_names(AZURE_BLOB_BOUNDARIES, ""):
            if "/" in name:
                countries_set.add(name.split("/", 1)[0])
    except Exception:
        pass
    countries = sorted(countries_set)
    allow = os.getenv("VIZ_ALLOWED_COUNTRIES", "").strip()
    if allow:
        allowed_set = {c.strip() for c in allow.split(",") if c.strip()}
        countries = [c for c in countries if c in allowed_set]
        print(f"Filtered by VIZ_ALLOWED_COUNTRIES to {len(countries)} countries.")
    if not countries:
        print("No countries found in blob. Exiting.")
        sys.exit(1)
    print(f"Found {len(countries)} countries: {countries[:5]}{'...' if len(countries) > 5 else ''}")

    # 2) For each country, read world_summary.json (precomputed pocket)
    world_summaries = {}
    for country in countries:
        for path in (f"{country}/pockets/home/world_summary.json", f"{country}/home/world_summary.json"):
            try:
                raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, path, timeout=30)
                summary = json.loads(raw.decode("utf-8"))
                break
            except Exception:
                continue
        else:
            continue
        try:
            if not isinstance(summary, dict):
                continue
            # Support both snake_case and alternate names from pipelines
            access = float(
                summary.get("pop_with_access") or summary.get("population_with_access") or summary.get("pop_with_access_30min") or 0
            )
            noaccess = float(
                summary.get("pop_without_access") or summary.get("population_without_access") or summary.get("pop_without_access_30min") or 0
            )
            fac = int(summary.get("facility_count", 0) or 0)
            pct = float(summary.get("access_pct", 0) or 0)
            # If world_summary has zero population, derive from province_summary then province_mode_threshold_stats (30 min driving)
            if (access + noaccess) <= 0:
                for ps_path in (
                    f"{country}/pockets/summary/province_summary.csv",
                    f"{country}/summary/province_summary.csv",
                ):
                    try:
                        df = read_csv_from_blob(AZURE_BLOB_POPULATION, ps_path)
                        if df is not None and len(df) > 0:
                            if "pop_with_access" in df.columns and "pop_without_access" in df.columns:
                                access = float(pd.to_numeric(df["pop_with_access"], errors="coerce").fillna(0).sum())
                                noaccess = float(pd.to_numeric(df["pop_without_access"], errors="coerce").fillna(0).sum())
                            if "facility_count" in df.columns:
                                fac = int(pd.to_numeric(df["facility_count"], errors="coerce").fillna(0).sum())
                            total = access + noaccess
                            pct = (100.0 * access / total) if total > 0 else 0.0
                            break
                    except Exception:
                        continue
                # Third source: province_mode_threshold_stats (30 min driving = range_value 1800)
                if (access + noaccess) <= 0:
                    for pmts_path in (
                        f"{country}/pockets/summary/province_mode_threshold_stats.csv",
                        f"{country}/summary/province_mode_threshold_stats.csv",
                    ):
                        try:
                            df = read_csv_from_blob(AZURE_BLOB_POPULATION, pmts_path)
                            if df is not None and len(df) > 0 and "pop_with_access" in df.columns and "pop_without_access" in df.columns:
                                # Use driving, time, 30 min (1800 s) to match "world, 30 min driving"
                                mask = (df.get("profile", "").astype(str).str.lower() == "driving") & (df.get("range_type", "").astype(str).str.lower() == "time") & (pd.to_numeric(df.get("range_value", 0), errors="coerce") == 1800)
                                if mask.any():
                                    sub = df.loc[mask]
                                    access = float(pd.to_numeric(sub["pop_with_access"], errors="coerce").fillna(0).sum())
                                    noaccess = float(pd.to_numeric(sub["pop_without_access"], errors="coerce").fillna(0).sum())
                                else:
                                    access = float(pd.to_numeric(df["pop_with_access"], errors="coerce").fillna(0).sum())
                                    noaccess = float(pd.to_numeric(df["pop_without_access"], errors="coerce").fillna(0).sum())
                                total = access + noaccess
                                pct = (100.0 * access / total) if total > 0 else 0.0
                                break
                        except Exception:
                            continue
            world_summaries[country] = {
                "pop_with_access": access,
                "pop_without_access": noaccess,
                "facility_count": fac,
                "access_pct": pct,
            }
        except Exception as e:
            print(f"  Skip {country}: {e}")

    payload = {
        "countries": countries,
        "world_summaries": world_summaries,
    }
    out = json.dumps(payload, indent=2)
    print(f"Built global.json: {len(countries)} countries, {len(world_summaries)} with summary ({len(out)} bytes)")

    # 3) Upload to blob at viz_precomputed/global.json
    try:
        blob_client = get_blob_service_client().get_blob_client(
            container=AZURE_BLOB_POPULATION, blob=PRECOMPUTED_PATH
        )
        blob_client.upload_blob(BytesIO(out.encode("utf-8")), overwrite=True)
        print(f"Uploaded to {AZURE_BLOB_POPULATION}/{PRECOMPUTED_PATH}")
    except Exception as e:
        print(f"Upload failed: {e}")
        sys.exit(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
