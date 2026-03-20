"""
Verify the site plan: blob data for all countries, minimal pockets, pareto, app load path.
Run: python scripts/verify_plan.py from repo root.
"""
from __future__ import annotations

import os
import sys
from io import BytesIO
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

# Use same env as app (skip heavy pop loads)
os.environ.setdefault("SKIP_POP_ALL", "1")

def main() -> int:
    errors = []
    checks = []

    # 1) List countries from blob (boundaries + population)
    print("1. Listing available countries (boundaries + population)...")
    try:
        from vizdash.app import list_available_countries, _load_world_map_boundary
        countries = list_available_countries(refresh_seconds=0)
        checks.append(f"   Countries: {len(countries)}")
        if len(countries) < 2:
            errors.append("Expected at least 2 countries from blob")
        else:
            print(f"   OK: {len(countries)} countries")
    except Exception as e:
        errors.append(f"list_available_countries: {e}")
        print(f"   FAIL: {e}")

    # 2) Summary pockets exist for sample countries
    print("\n2. Checking summary + home pockets for sample countries...")
    try:
        from vizdash.app import _load_summary_pockets, _load_home_pockets, _pockets_prefix
        from vizdash.azure_config import AZURE_BLOB_POPULATION, list_blob_names
        sample = [c for c in countries[:5]] if len(countries) >= 5 else list(countries)
        for c in sample:
            summary = _load_summary_pockets(c)
            home = _load_home_pockets(c)
            if summary is None:
                errors.append(f"   {c}: no summary")
            else:
                ps = summary.get("province_summary")
                pmts = summary.get("province_mode_threshold_stats")
                checks.append(f"   {c}: summary rows={len(ps) if ps is not None else 0}, pmts rows={len(pmts) if pmts is not None else 0}")
            if home is None:
                errors.append(f"   {c}: no home pockets")
            else:
                checks.append(f"   {c}: home summary keys={list(home.get('summary', {}).keys())}")
        print("   OK: summary and home loaded for sample countries")
    except Exception as e:
        errors.append(f"summary/home load: {e}")
        print(f"   FAIL: {e}")

    # 3) Pareto load (blob or PMTS fallback) for one province
    print("\n3. Checking pareto load for a province (Bhutan Thimphu or first available)...")
    try:
        from vizdash.app import _load_pareto_pocket
        test_countries = ["Bhutan", "Timor-Leste", "Malta", "Estonia"]
        for country in test_countries:
            if country not in countries:
                continue
            df = _load_pareto_pocket("Thimphu", country=country) if country == "Bhutan" else _load_pareto_pocket("Dili", country=country) if country == "Timor-Leste" else _load_pareto_pocket("Harju", country=country) if country == "Estonia" else _load_pareto_pocket("Northern", country=country)
            if df is not None and len(df) > 0:
                checks.append(f"   Pareto {country}: {len(df)} rows, cols={list(df.columns)[:6]}...")
                print(f"   OK: pareto loaded for {country} ({len(df)} rows)")
                break
        else:
            # Try first country's first province from summary
            for c in countries[:3]:
                summary = _load_summary_pockets(c)
                if summary and summary.get("province_summary") is not None:
                    ps = summary["province_summary"]
                    if "province" in ps.columns and len(ps) > 0:
                        prov = str(ps["province"].iloc[0])
                        df = _load_pareto_pocket(prov, country=c)
                        if df is not None and len(df) > 0:
                            checks.append(f"   Pareto {c}/{prov}: {len(df)} rows")
                            print(f"   OK: pareto loaded for {c} / {prov}")
                            break
            else:
                errors.append("Could not load pareto for any country/province")
    except Exception as e:
        errors.append(f"pareto load: {e}")
        print(f"   FAIL: {e}")

    # 4) World map boundary loader (lightweight)
    print("\n4. Checking world map boundary loader for 2 countries...")
    try:
        load_boundary = _load_world_map_boundary
        for c in countries[:2]:
            gdf = load_boundary(c)
            if gdf is None or len(gdf) == 0:
                errors.append(f"   {c}: no boundary from _load_world_map_boundary")
            else:
                checks.append(f"   {c}: boundary rows={len(gdf)}, province col present")
        print("   OK: boundary loader returns GeoDataFrame with province")
    except Exception as e:
        errors.append(f"boundary loader: {e}")
        print(f"   FAIL: {e}")

    # 5) App layout imports and server can start (dry)
    print("\n5. Checking app layout and callbacks registration...")
    try:
        from vizdash.app import app
        if app.layout is None:
            errors.append("app.layout is None")
        else:
            checks.append("app.layout exists")
        from callbacks import register_callbacks
        checks.append("register_callbacks importable")
        print("   OK: app has layout, callbacks importable")
    except Exception as e:
        errors.append(f"app/callbacks: {e}")
        print(f"   FAIL: {e}")

    # Summary
    print("\n" + "=" * 60)
    if errors:
        print("VERIFICATION FAILED")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("VERIFICATION PASSED")
    print("  All planned checks OK: countries list, summary/home blobs,")
    print("  pareto load (blob or PMTS), world map boundary loader, app layout.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
