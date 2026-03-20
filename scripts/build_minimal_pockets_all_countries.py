"""
Build Timor-Leste-style minimal pocket data for every country that has boundaries in blob.

Imitates Timor-Leste's blob structure so the site works seamlessly for every country.
For each country we create and upload to population-data:
  - {country}/pockets/summary/province_summary.csv
  - {country}/pockets/summary/province_mode_threshold_stats.csv
  - {country}/pockets/summary/choropleth_gdf.geojson
  - {country}/pockets/home/world_summary.json
  - {country}/pockets/home/world_outline.geojson

Data is minimal (zeros) when the country has no population/facilities data.
After this, run build_pareto_all_countries.py to generate pareto from PMTS for all countries.

Usage:
  python build_minimal_pockets_all_countries.py           # all countries from boundaries
  COUNTRIES=Bhutan,Georgia python build_minimal_pockets_all_countries.py
  UPLOAD=0 python build_minimal_pockets_all_countries.py  # dry run, no upload
"""
from __future__ import annotations

import json
import os
import sys
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import pandas as pd

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from vizdash.azure_config import (
    AZURE_BLOB_BOUNDARIES,
    AZURE_BLOB_FACILITIES,
    AZURE_BLOB_POPULATION,
    get_blob_service_client,
    list_blob_names,
    read_blob_as_bytes,
    read_geojson_from_blob,
)

OUT_DIR = _REPO / "data_pockets"
CRS_WGS84 = "EPSG:4326"

# Standard thresholds (same as app / Timor-Leste)
PROFILES = ["driving", "walking"]
TIME_VALUES = [900, 1800]
DISTANCE_VALUES = [2.0, 5.0, 10.0]


def _pockets_prefix(country: str) -> str:
    return f"{country}/pockets"


def _country_filename(country: str, suffix: str) -> str:
    return f"{country}_{suffix}"


def _select_blob_for_country(container: str, country: str, preferred: list[str]) -> str | None:
    names = list_blob_names(container, f"{country}/")
    if not names:
        return None
    for cand in preferred:
        for name in names:
            if name.lower().endswith(cand.lower()):
                return name
    return min(names, key=lambda n: n.lower())


def _load_admin1(country: str) -> gpd.GeoDataFrame | None:
    admin_blob = _select_blob_for_country(
        AZURE_BLOB_BOUNDARIES,
        country,
        ["geo_boundaries_admin.geojson", "boundaries.geojson", "_boundaries.geojson"],
    )
    if not admin_blob:
        return None
    try:
        raw = read_blob_as_bytes(AZURE_BLOB_BOUNDARIES, admin_blob, timeout=600)
        admin1_raw = gpd.read_file(BytesIO(raw)).to_crs(CRS_WGS84)
    except Exception:
        return None
    name_col = None
    for c in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"]:
        if c in admin1_raw.columns:
            name_col = c
            break
    if name_col is None:
        return None
    admin1 = admin1_raw.rename(columns={name_col: "province"}).drop_duplicates(subset="province").copy()
    admin1["province"] = admin1["province"].astype(str).str.strip()
    return admin1


def _load_facilities_or_empty(country: str) -> gpd.GeoDataFrame:
    fac_blob = _select_blob_for_country(
        AZURE_BLOB_FACILITIES,
        country,
        ["current_hospitals.geojson", "facilities_data.geojson", "_facilities_data.geojson"],
    )
    if not fac_blob:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs=CRS_WGS84)
    try:
        return read_geojson_from_blob(AZURE_BLOB_FACILITIES, fac_blob).to_crs(CRS_WGS84)
    except Exception:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs=CRS_WGS84)


def _list_countries_from_boundaries() -> list[str]:
    names = list_blob_names(AZURE_BLOB_BOUNDARIES, "")
    prefixes = set()
    for n in names:
        if "/" in n:
            prefixes.add(n.split("/", 1)[0])
    return sorted(prefixes)


def _build_minimal_summary_and_home(
    country: str,
    admin1: gpd.GeoDataFrame,
    facilities: gpd.GeoDataFrame,
) -> tuple[Path, Path, Path, Path, Path]:
    """Build province_summary, PMTS, choropleth, world_summary, world_outline (Timor-Leste structure)."""
    summary_dir = OUT_DIR / country / "summary"
    home_dir = OUT_DIR / country / "home"
    summary_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)

    provinces = admin1["province"].tolist()
    # Facility count per province (0 if no facilities)
    if len(facilities) > 0 and "geometry" in facilities.columns:
        fac_joined = gpd.sjoin(facilities, admin1[["province", "geometry"]], how="left", predicate="within")
        fac_count = fac_joined.groupby("province").size().reset_index(name="facility_count")
    else:
        fac_count = pd.DataFrame(columns=["province", "facility_count"])

    province_summary = pd.DataFrame({
        "province": provinces,
        "pop_with_access": 0.0,
        "pop_without_access": 0.0,
        "total": 0.0,
        "access_pct": 0.0,
        "no_access_pct": 100.0,
    })
    province_summary = province_summary.merge(fac_count, on="province", how="left").fillna({"facility_count": 0})
    province_summary["facility_count"] = province_summary["facility_count"].astype(int)
    province_summary_path = summary_dir / "province_summary.csv"
    province_summary.to_csv(province_summary_path, index=False)

    # PMTS: one row per (province, profile, range_type, range_value) with zeros
    rows = []
    for prov in provinces:
        for profile in PROFILES:
            for rval in TIME_VALUES:
                rows.append({
                    "province": prov,
                    "profile": profile,
                    "range_type": "time",
                    "range_value": rval,
                    "pop_with_access": 0.0,
                    "pop_without_access": 0.0,
                    "total": 0.0,
                    "access_pct": 0.0,
                    "no_access_pct": 100.0,
                    "facility_count": int(province_summary.loc[province_summary["province"] == prov, "facility_count"].iloc[0]),
                })
            for rval in DISTANCE_VALUES:
                rows.append({
                    "province": prov,
                    "profile": profile,
                    "range_type": "distance",
                    "range_value": rval,
                    "pop_with_access": 0.0,
                    "pop_without_access": 0.0,
                    "total": 0.0,
                    "access_pct": 0.0,
                    "no_access_pct": 100.0,
                    "facility_count": int(province_summary.loc[province_summary["province"] == prov, "facility_count"].iloc[0]),
                })
    pmts = pd.DataFrame(rows)
    pmts_path = summary_dir / "province_mode_threshold_stats.csv"
    pmts.to_csv(pmts_path, index=False)

    choropleth_gdf = admin1.merge(province_summary, on="province", how="left")
    choropleth_path = summary_dir / "choropleth_gdf.geojson"
    choropleth_gdf.to_file(choropleth_path, driver="GeoJSON")

    # World summary (national totals)
    nat_access = float(province_summary["pop_with_access"].sum())
    nat_noaccess = float(province_summary["pop_without_access"].sum())
    nat_fac = int(province_summary["facility_count"].sum())
    total_pop = nat_access + nat_noaccess
    access_pct = (100.0 * nat_access / total_pop) if total_pop > 0 else 0.0
    summary_payload = {
        "pop_with_access": nat_access,
        "pop_without_access": nat_noaccess,
        "facility_count": nat_fac,
        "total_pop": total_pop,
        "access_pct": access_pct,
    }
    world_summary_path = home_dir / "world_summary.json"
    world_summary_path.write_text(json.dumps(summary_payload), encoding="utf-8")

    try:
        union = getattr(admin1.geometry, "union_all", lambda: None)()
        if union is None:
            union = admin1.unary_union
    except Exception:
        union = admin1.unary_union
    if union is not None and not union.is_empty:
        outline = gpd.GeoDataFrame(geometry=[union], crs=admin1.crs)
        world_outline_path = home_dir / "world_outline.geojson"
        outline.to_file(world_outline_path, driver="GeoJSON")
    else:
        world_outline_path = home_dir / "world_outline.geojson"
        world_outline_path.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")

    return province_summary_path, pmts_path, choropleth_path, world_summary_path, world_outline_path


def _upload_folder_to_blob(country: str, local_folder: Path, blob_subdir: str) -> int:
    client = get_blob_service_client()
    count = 0
    for path in sorted(local_folder.glob("*")):
        if path.is_dir():
            continue
        blob_name = f"{_pockets_prefix(country)}/{blob_subdir}/{path.name}"
        blob_client = client.get_blob_client(container=AZURE_BLOB_POPULATION, blob=blob_name)
        try:
            with open(path, "rb") as f:
                blob_client.upload_blob(f, overwrite=True, timeout=300)
            print(f"  Uploaded {blob_name}")
            count += 1
        except Exception as e:
            print(f"  FAILED {blob_name}: {e}")
    return count


def main() -> int:
    upload = os.getenv("UPLOAD", "1") == "1"
    countries_env = os.getenv("COUNTRIES", "").strip()
    if countries_env:
        countries = [c.strip() for c in countries_env.split(",") if c.strip()]
    else:
        countries = _list_countries_from_boundaries()

    print(f"Building minimal pockets (Timor-Leste structure) for {len(countries)} countries (upload={upload})...")
    done = 0
    for country in countries:
        print(f"\n[{country}]")
        admin1 = _load_admin1(country)
        if admin1 is None or len(admin1) == 0:
            print("  No admin boundaries. Skip.")
            continue
        facilities = _load_facilities_or_empty(country)
        try:
            _build_minimal_summary_and_home(country, admin1, facilities)
        except Exception as e:
            print(f"  Build failed: {e}")
            continue
        if upload:
            _upload_folder_to_blob(country, OUT_DIR / country / "summary", "summary")
            _upload_folder_to_blob(country, OUT_DIR / country / "home", "home")
        done += 1
    print(f"\nDone. Processed {done} countries.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
