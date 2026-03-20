"""
Diagnose data flow: what the code expects vs what blob has, and whether all relevant rows are used.
Run: python diagnose_data_flow.py [country]
"""
from pathlib import Path
import sys
_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import json
import sys
from io import BytesIO

import pandas as pd

try:
    from vizdash.azure_config import (
        AZURE_BLOB_POPULATION,
        read_blob_as_bytes,
        read_csv_from_blob,
    )
except Exception as e:
    print("Azure config failed:", e)
    sys.exit(1)

def _pockets_prefix(country: str) -> str:
    return f"{country}/pockets"

def main():
    country = (sys.argv[1] if len(sys.argv) > 1 else "Timor-Leste").strip()
    print(f"=== Data flow diagnostic: {country} ===\n")

    # 1) Load province_summary
    try:
        ps = read_csv_from_blob(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_summary.csv")
    except Exception as e:
        print("1. province_summary: FAILED", e)
        ps = None
    if ps is not None:
        required = {"province", "pop_with_access", "pop_without_access", "facility_count"}
        missing = required - set(ps.columns)
        print(f"1. province_summary: {len(ps)} rows, columns OK={missing == set()}")
        if missing:
            print(f"   Missing columns: {missing}")
        tot_acc = ps["pop_with_access"].sum()
        tot_no = ps["pop_without_access"].sum()
        print(f"   Sum pop_with_access={tot_acc:.0f}, pop_without_access={tot_no:.0f}, total provinces={len(ps)}")

    # 2) Load province_mode_threshold_stats and simulate _build_stats_lookup
    try:
        raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_mode_threshold_stats.csv")
        pmts = pd.read_csv(BytesIO(raw))
    except Exception as e:
        print("2. province_mode_threshold_stats: FAILED", e)
        pmts = None
    if pmts is not None:
        need = {"province", "profile", "range_type", "range_value", "pop_with_access", "pop_without_access", "facility_count"}
        missing = need - set(pmts.columns)
        print(f"2. province_mode_threshold_stats: {len(pmts)} rows, columns OK={missing == set()}")
        if missing:
            print(f"   Missing: {missing}")
        pmts["province"] = pmts["province"].astype(str).str.strip()
        pmts["profile"] = pmts["profile"].astype(str).str.strip().str.lower()
        pmts["range_type"] = pmts["range_type"].astype(str).str.strip().str.lower()
        pmts["range_value"] = pd.to_numeric(pmts["range_value"], errors="coerce")
        # Simulate lookup key: (province, profile, range_type, float(range_value))
        lookup = {}
        for _, r in pmts.iterrows():
            key = (r["province"], r["profile"], r["range_type"], float(r["range_value"]))
            lookup[key] = (float(r["pop_with_access"]), float(r["pop_without_access"]), int(r["facility_count"]))
        print(f"   Lookup size: {len(lookup)} keys")
        # Check 30 min driving (time 1800) for first province
        if len(ps) > 0:
            first_prov = str(ps["province"].iloc[0]).strip()
            key_30 = (first_prov, "driving", "time", 1800.0)
            if key_30 in lookup:
                print(f"   Sample key ({first_prov}, driving, time, 1800): FOUND -> {lookup[key_30]}")
            else:
                print(f"   Sample key ({first_prov}, driving, time, 1800): NOT FOUND (province stats may fallback to province_summary)")
                # Show what keys exist for this province
                prov_keys = [k for k in lookup if k[0] == first_prov]
                print(f"   Keys for {first_prov}: {len(prov_keys)} e.g. {prov_keys[:3]}")

    # 3) Pareto: list and load first available province CSV
    try:
        from vizdash.azure_config import list_blob_names
        pareto_names = [n for n in list_blob_names(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/pareto/") if n.endswith(".csv")]
        if pareto_names:
            raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, pareto_names[0])
            pareto = pd.read_csv(BytesIO(raw))
        else:
            pareto = None
    except Exception as e:
        print("3. Pareto: no pocket or read failed", e)
        pareto = None
    if pareto is not None:
        required_pareto = {"province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct"}
        missing = required_pareto - set(pareto.columns)
        print(f"3. Pareto sample: {len(pareto)} rows, columns OK={missing == set()}")
        if missing:
            print(f"   Missing: {missing}")
        # Filter as callback: province, driving, time, 1800
        pareto["range_value"] = pd.to_numeric(pareto["range_value"], errors="coerce")
        subset = pareto[
            (pareto["profile"].astype(str).str.lower() == "driving") &
            (pareto["range_type"].astype(str).str.lower() == "time") &
            (pareto["range_value"] == 1800.0)
        ]
        print(f"   Rows matching (driving, time, 1800): {len(subset)} (all provinces in this file)")
        if len(subset) > 0:
            print(f"   Unique provinces in match: {subset['province'].nunique()}")

    # 4) Home summary (world_summary.json)
    try:
        raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/home/world_summary.json")
        home = json.loads(raw.decode("utf-8"))
        print(f"4. world_summary.json: present, keys={list(home.keys())}")
        print(f"   pop_with_access={home.get('pop_with_access')}, pop_without_access={home.get('pop_without_access')}, facility_count={home.get('facility_count')}")
    except Exception as e:
        print("4. world_summary.json: missing or failed -> country stats will use province_summary sum only")

    # 5) Choropleth: check if province names align with province_summary
    try:
        import geopandas as gpd
        raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/choropleth_gdf.geojson")
        choro = gpd.read_file(BytesIO(raw))
        choro_provs = set(choro["province"].astype(str).str.strip()) if "province" in choro.columns else set()
        if ps is not None:
            ps_provs = set(ps["province"].astype(str).str.strip())
            only_in_ps = ps_provs - choro_provs
            only_in_choro = choro_provs - ps_provs
            print(f"5. Choropleth vs province_summary: choropleth {len(choro)} rows, province_summary {len(ps)} rows")
            if only_in_ps:
                print(f"   Provinces in province_summary but not in choropleth: {only_in_ps}")
            if only_in_choro:
                print(f"   Provinces in choropleth but not in province_summary: {only_in_choro}")
            if not only_in_ps and not only_in_choro:
                print("   Province names match.")
    except Exception as e:
        print("5. Choropleth: could not load or compare", e)

    print("\n=== End diagnostic ===")

if __name__ == "__main__":
    main()
