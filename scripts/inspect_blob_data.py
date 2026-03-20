"""
Inspect blob data for a country: list summary/home/pareto blobs and print sample contents.
Run: python inspect_blob_data.py [country]
Example: python inspect_blob_data.py Timor-Leste
"""
from pathlib import Path
import sys
_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import json
import sys
from io import BytesIO

try:
    from vizdash.azure_config import (
        AZURE_BLOB_POPULATION,
        AZURE_BLOB_REPORTING,
        list_blob_names,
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
    print(f"=== Blob data for: {country} ===\n")

    # List population-data blobs under country
    prefix = f"{country}/"
    pop_names = list_blob_names(AZURE_BLOB_POPULATION, prefix)
    print(f"population-data/{prefix}* : {len(pop_names)} blobs")
    for n in sorted(pop_names)[:30]:
        print(f"  {n}")
    if len(pop_names) > 30:
        print(f"  ... and {len(pop_names) - 30} more")

    # Summary pockets
    summary_prefix = f"{_pockets_prefix(country)}/summary/"
    summary_names = [n for n in pop_names if n.startswith(summary_prefix)]
    print(f"\nSummary pockets: {len(summary_names)}")
    for n in summary_names:
        print(f"  {n}")

    # Read province_summary.csv
    try:
        df = read_csv_from_blob(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_summary.csv")
        print(f"\nprovince_summary.csv: {len(df)} rows")
        if len(df) > 0:
            print(df.head().to_string())
            print("\nColumn dtypes:", df.dtypes.to_dict())
            if "pop_with_access" in df.columns and "pop_without_access" in df.columns:
                total_acc = df["pop_with_access"].sum()
                total_no = df["pop_without_access"].sum()
                print(f"Sum pop_with_access: {total_acc}, pop_without_access: {total_no}")
    except Exception as e:
        print(f"Could not read province_summary.csv: {e}")

    # Read world_summary.json
    try:
        raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/home/world_summary.json")
        summary = json.loads(raw.decode("utf-8"))
        print(f"\nworld_summary.json: {json.dumps(summary, indent=2)}")
    except Exception as e:
        print(f"Could not read world_summary.json: {e}")

    # Pareto: list and sample
    pareto_prefix = f"{_pockets_prefix(country)}/pareto/"
    pareto_names = [n for n in pop_names if n.startswith(pareto_prefix)]
    print(f"\nPareto pockets: {len(pareto_names)}")
    for n in pareto_names[:10]:
        print(f"  {n}")
    if pareto_names:
        try:
            first = pareto_names[0]
            raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, first)
            import pandas as pd
            df = pd.read_csv(BytesIO(raw))
            print(f"\nSample pareto ({first}): {len(df)} rows, columns: {list(df.columns)}")
            print(df.head(3).to_string())
        except Exception as e:
            print(f"Could not read first pareto: {e}")

    # Reporting-data facility_coverage
    rep_names = list_blob_names(AZURE_BLOB_REPORTING, f"{country}/")
    cov_names = [n for n in rep_names if "facility_coverage" in n.lower() or "coverage" in n.lower()]
    print(f"\nreporting-data/{country}/* (coverage): {len(cov_names)}")
    for n in cov_names[:15]:
        print(f"  {n}")

if __name__ == "__main__":
    main()
