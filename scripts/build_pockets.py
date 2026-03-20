"""
Build lightweight data pockets for fast page loads.
"""
from __future__ import annotations

import os
import sys
import json
import ast
import re
from pathlib import Path

import geopandas as gpd
import pandas as pd

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

BASE_DIR = _REPO
VIZ_NEW_DIR = _REPO / "samples" / "Viz_new"
POCKETS_DIR = _REPO / "data_pockets"
PROV_POCKET_DIR = POCKETS_DIR / "province_pop"
HOME_POCKET_DIR = POCKETS_DIR / "home"
PARETO_POCKET_DIR = POCKETS_DIR / "pareto"

ADMIN1_PATH = VIZ_NEW_DIR / "Timor-Leste_geo_boundaries_admin.geojson"
POP_ACCESS_PATH = VIZ_NEW_DIR / "Timor-Leste_pop_with_access.geojson"
POP_NOACCESS_PATH = VIZ_NEW_DIR / "Timor-Leste_pop_without_access.geojson"
FACILITIES_PATH = VIZ_NEW_DIR / "Timor-Leste_current_hospitals.geojson"
PARETO_PATH = VIZ_NEW_DIR / "facility_coverage_with_locations.csv"
CRS_WGS84 = "EPSG:4326"


PROFILE_MAP = {
    "driving-car": "driving",
    "car": "driving",
    "drive": "driving",
    "foot": "walking",
    "foot-walking": "walking",
    "pedestrian": "walking",
}
RANGE_TYPE_MAP = {
    "mins": "time",
    "minute": "time",
    "minutes": "time",
    "time (min)": "time",
    "time_min": "time",
    "time_minute": "time",
    "sec": "time",
    "second": "time",
    "seconds": "time",
    "time (s)": "time",
    "time_sec": "time",
    "km": "distance",
    "kms": "distance",
    "kilometer": "distance",
    "kilometers": "distance",
}


def _norm_cols(df: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    cols = {c.lower(): c for c in df.columns}
    prof = cols.get("profile") or cols.get("mode") or cols.get("transport") or cols.get("transport_mode")
    rtyp = cols.get("range_type") or cols.get("type") or cols.get("metric") or cols.get("rangeunit") or cols.get("range_units")
    rval = cols.get("range_value") or cols.get("value") or cols.get("range") or cols.get("threshold")
    pop = cols.get("population") or cols.get("pop") or cols.get("people")

    if any(v is None for v in (prof, rtyp, rval, pop)) or "geometry" not in df.columns:
        raise ValueError("Population file missing required columns: profile/range_type/range_value/population")

    out = df.rename(columns={prof: "profile", rtyp: "range_type", rval: "range_value", pop: "population"}).copy()
    out["profile"] = out["profile"].astype(str).str.strip().str.lower().replace(PROFILE_MAP)
    out["range_type"] = out["range_type"].astype(str).str.strip().str.lower().replace(RANGE_TYPE_MAP)
    out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
    out["population"] = pd.to_numeric(out["population"], errors="coerce").fillna(0)
    return out


def filter_population(df: gpd.GeoDataFrame, mode: str, kind: str, value_seconds: float) -> gpd.GeoDataFrame:
    if df is None or len(df) == 0:
        return df
    prof_val = "walking" if str(mode).lower() == "walking" else "driving"
    mode_ok = df["profile"] == prof_val
    if kind == "time":
        v = float(value_seconds)
        allowed = {v, v / 60.0}
        return df.loc[mode_ok & (df["range_type"] == "time") & (df["range_value"].isin(allowed))].copy()
    return df.loc[mode_ok & (df["range_type"] == "distance") & (df["range_value"] == float(value_seconds))].copy()


def _drop_sjoin_index_cols(*dfs):
    for df in dfs:
        if isinstance(df, (pd.DataFrame, gpd.GeoDataFrame)) and len(df):
            df.drop(columns=["index_left", "index_right"], inplace=True, errors="ignore")


def _load_admin1() -> gpd.GeoDataFrame:
    admin1_raw = gpd.read_file(ADMIN1_PATH).to_crs(CRS_WGS84)
    name_col = next(
        (c for c in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"] if c in admin1_raw.columns),
        None,
    )
    if name_col is None:
        raise ValueError("Admin-1 file must contain a province name column (e.g., NAME_1).")
    admin1 = admin1_raw.rename(columns={name_col: "province"}).drop_duplicates(subset="province").copy()
    admin1["province"] = admin1["province"].astype(str).str.strip()
    return admin1


def _parse_hosp_ids(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return []
    s = str(v).strip()
    try:
        out = ast.literal_eval(s)
        if isinstance(out, (list, tuple)):
            return [int(x) for x in out]
    except Exception:
        pass
    return [int(x) for x in re.split(r"[;,]\s*", s) if x.strip().isdigit()]


def _parse_locations(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return []
    if isinstance(v, (list, tuple)):
        out = []
        for p in v:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                try:
                    out.append((float(p[0]), float(p[1])))
                except Exception:
                    continue
        return out
    s = re.sub(r"(?:np\.|numpy\.)?float(?:16|32|64)?\s*\(", "(", str(v).strip())
    try:
        out = ast.literal_eval(s)
        if isinstance(out, (list, tuple)):
            cleaned = []
            for p in out:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    cleaned.append((float(p[0]), float(p[1])))
            return cleaned
    except Exception:
        return []
    return []


def _norm_pareto_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"locations": "string"})
    cl = {c.lower().strip(): c for c in df.columns}

    def pick(*cands):
        for k in cands:
            if k in cl:
                return cl[k]
        return None

    col_prov = pick("admin_area", "province", "name_1", "adm1_en", "adm1")
    col_prof = pick("profile", "mode", "transport", "transport_mode")
    col_rtyp = pick("range_type", "type", "metric", "rangeunit", "range_units")
    col_rval = pick("range_value", "value", "range", "threshold")
    col_nf = pick("num_facilities", "facilities", "n_facilities", "n_fac", "k")
    col_pct = pick("coverage_pct", "coverage_percent", "coverage_percentage", "pct", "percent", "percentage")
    col_hids = pick("hosp_ids", "hospital_ids", "ids")
    col_locs = pick("locations", "location", "coords", "coordinates")

    missing = [
        n for n, v in {
            "province": col_prov,
            "profile": col_prof,
            "range_type": col_rtyp,
            "range_value": col_rval,
            "num_facilities": col_nf,
            "coverage_pct": col_pct,
            "locations": col_locs,
        }.items() if v is None
    ]
    if missing:
        raise ValueError(f"Pareto CSV missing columns: {missing}")

    out = df.rename(columns={
        col_prov: "province",
        col_prof: "profile",
        col_rtyp: "range_type",
        col_rval: "range_value",
        col_nf: "num_facilities",
        col_pct: "coverage_pct",
        col_hids: "hosp_ids" if col_hids else col_hids,
        col_locs: "locations",
    }).copy()

    out["province"] = out["province"].astype(str).str.strip()
    out["profile"] = out["profile"].astype(str).str.strip().str.lower().replace(PROFILE_MAP)
    out["range_type"] = out["range_type"].astype(str).str.strip().str.lower().replace(RANGE_TYPE_MAP)
    out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
    out["num_facilities"] = pd.to_numeric(out["num_facilities"], errors="coerce").fillna(0).astype(int)
    out["coverage_pct"] = pd.to_numeric(out["coverage_pct"], errors="coerce")
    if "hosp_ids" in out.columns:
        out["hosp_ids"] = out["hosp_ids"].apply(_parse_hosp_ids)
    else:
        out["hosp_ids"] = [[] for _ in range(len(out))]
    out["locations"] = out["locations"].apply(_parse_locations)
    out.dropna(subset=["province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct"], inplace=True)
    return out


def _write_world_pockets(admin1: gpd.GeoDataFrame, province_summary: pd.DataFrame) -> tuple[Path, Path]:
    HOME_POCKET_DIR.mkdir(parents=True, exist_ok=True)
    world_summary_path = HOME_POCKET_DIR / "world_summary.json"
    world_outline_path = HOME_POCKET_DIR / "world_outline.geojson"

    nat_access = float(province_summary["pop_with_access"].sum()) if "pop_with_access" in province_summary.columns else 0.0
    nat_noaccess = float(province_summary["pop_without_access"].sum()) if "pop_without_access" in province_summary.columns else 0.0
    nat_fac = int(province_summary["facility_count"].sum()) if "facility_count" in province_summary.columns else 0
    total_pop = nat_access + nat_noaccess
    access_pct = (100.0 * nat_access / total_pop) if total_pop > 0 else 0.0

    summary_payload = {
        "pop_with_access": nat_access,
        "pop_without_access": nat_noaccess,
        "facility_count": nat_fac,
        "total_pop": total_pop,
        "access_pct": access_pct,
    }
    world_summary_path.write_text(json.dumps(summary_payload), encoding="utf-8")

    if len(admin1) > 0:
        outline = gpd.GeoDataFrame(geometry=[admin1.unary_union], crs=admin1.crs)
        outline.to_file(world_outline_path, driver="GeoJSON")
    else:
        world_outline_path.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")

    return world_summary_path, world_outline_path


def build_province_pockets() -> tuple[list[Path], Path, Path, Path, Path, Path, list[Path]]:
    admin1 = _load_admin1()

    PROV_POCKET_DIR.mkdir(parents=True, exist_ok=True)
    out_paths: list[Path] = []

    skip_province = os.getenv("SKIP_PROVINCE_POCKETS", "0") == "1"
    if not skip_province:
        access_gdf = _norm_cols(gpd.read_file(POP_ACCESS_PATH).to_crs(CRS_WGS84))
        access_gdf = access_gdf.copy()
        access_gdf["color"] = [[0, 200, 0]] * len(access_gdf)
        access_gdf["has_access"] = True

        no_access_gdf = _norm_cols(gpd.read_file(POP_NOACCESS_PATH).to_crs(CRS_WGS84))
        no_access_gdf = no_access_gdf.copy()
        no_access_gdf["color"] = [[255, 0, 0]] * len(no_access_gdf)
        no_access_gdf["has_access"] = False

        pop_all = gpd.GeoDataFrame(
            pd.concat([access_gdf, no_access_gdf], ignore_index=True),
            geometry="geometry",
            crs=CRS_WGS84,
        )
        pop_all["lon"] = pop_all.geometry.x
        pop_all["lat"] = pop_all.geometry.y
        pop_all.dropna(subset=["lon", "lat"], inplace=True)

        pop_base = pop_all[[
            "geometry", "lon", "lat", "color", "profile",
            "range_type", "range_value", "population", "has_access",
        ]].copy()
        joined = gpd.sjoin(pop_base, admin1[["province", "geometry"]], how="left", predicate="within")
        joined["province"] = joined["province"].astype(str).str.strip()
        joined = joined.dropna(subset=["province"])

        keep_cols = ["lon", "lat", "color", "profile", "range_type", "range_value", "population", "has_access"]
        for prov, df in joined.groupby("province"):
            out = df[keep_cols].copy()
            out_path = PROV_POCKET_DIR / f"{prov}.csv"
            out.to_csv(out_path, index=False)
            out_paths.append(out_path)
    else:
        out_paths = sorted(PROV_POCKET_DIR.glob("*.csv"))
        if not out_paths:
            raise ValueError("SKIP_PROVINCE_POCKETS=1 but no province pocket CSVs found.")

    # Summary pockets
    summary_dir = POCKETS_DIR / "summary"
    summary_dir.mkdir(parents=True, exist_ok=True)

    # Summary from existing pocket CSVs (fast, no spatial joins)
    pocket_frames = []
    for path in out_paths:
        df = pd.read_csv(path)
        df["province"] = path.stem
        pocket_frames.append(df)
    pop_all_df = pd.concat(pocket_frames, ignore_index=True) if pocket_frames else pd.DataFrame()
    if len(pop_all_df):
        pop_all_df["profile"] = pop_all_df["profile"].astype(str).str.strip().str.lower()
        pop_all_df["range_type"] = pop_all_df["range_type"].astype(str).str.strip().str.lower()
        pop_all_df["range_value"] = pd.to_numeric(pop_all_df["range_value"], errors="coerce")
        pop_all_df["population"] = pd.to_numeric(pop_all_df["population"], errors="coerce").fillna(0)
        pop_all_df["has_access"] = pop_all_df["has_access"].astype(bool)

    access_30 = pop_all_df[
        (pop_all_df["profile"] == "driving")
        & (pop_all_df["range_type"] == "time")
        & (pop_all_df["range_value"].isin([1800, 30]))
        & (pop_all_df["has_access"])
    ]
    noacc_30 = pop_all_df[
        (pop_all_df["profile"] == "driving")
        & (pop_all_df["range_type"] == "time")
        & (pop_all_df["range_value"].isin([1800, 30]))
        & (~pop_all_df["has_access"])
    ]

    access_stats = (
        access_30.groupby("province", as_index=False)["population"]
        .sum()
        .rename(columns={"population": "pop_with_access"})
    ) if len(access_30) else pd.DataFrame(columns=["province", "pop_with_access"])
    no_access_stats = (
        noacc_30.groupby("province", as_index=False)["population"]
        .sum()
        .rename(columns={"population": "pop_without_access"})
    ) if len(noacc_30) else pd.DataFrame(columns=["province", "pop_without_access"])

    summary = pd.merge(access_stats, no_access_stats, on="province", how="outer").fillna(0)
    summary["total"] = summary["pop_with_access"] + summary["pop_without_access"]
    summary["access_pct"] = (
        (100.0 * summary["pop_with_access"] / summary["total"]).where(summary["total"] > 0, 0.0)
    ).round(2)
    summary["no_access_pct"] = (100.0 - summary["access_pct"]).round(2)

    current_fac = gpd.read_file(FACILITIES_PATH).to_crs(CRS_WGS84)
    fac_joined = gpd.sjoin(current_fac, admin1[["province", "geometry"]], how="left", predicate="within")
    fac_count = fac_joined.groupby("province").size().reset_index(name="facility_count")

    province_summary = (
        summary.merge(fac_count, on="province", how="left")
        .merge(admin1[["province"]], on="province", how="left")
        .fillna({"facility_count": 0})
    )
    province_summary_path = summary_dir / "province_summary.csv"
    province_summary.to_csv(province_summary_path, index=False)

    choropleth_gdf = admin1.merge(province_summary, on="province", how="left")
    choropleth_path = summary_dir / "choropleth_gdf.geojson"
    choropleth_gdf.to_file(choropleth_path, driver="GeoJSON")

    # Dynamic stats pocket from pocket CSVs
    grp = (
        pop_all_df.groupby(["province", "profile", "range_type", "range_value", "has_access"], as_index=False)["population"]
        .sum()
    ) if len(pop_all_df) else pd.DataFrame(columns=["province", "profile", "range_type", "range_value", "has_access", "population"])
    piv = (
        grp.pivot_table(
            index=["province", "profile", "range_type", "range_value"],
            columns="has_access",
            values="population",
            aggfunc="sum",
            fill_value=0,
        )
        .reset_index()
    )
    if True not in piv.columns:
        piv[True] = 0.0
    if False not in piv.columns:
        piv[False] = 0.0
    province_mode_threshold_stats = piv.rename(columns={True: "pop_with_access", False: "pop_without_access"}).copy()
    province_mode_threshold_stats["total"] = province_mode_threshold_stats["pop_with_access"] + province_mode_threshold_stats["pop_without_access"]
    province_mode_threshold_stats["access_pct"] = (
        (100.0 * province_mode_threshold_stats["pop_with_access"] / province_mode_threshold_stats["total"])
        .where(province_mode_threshold_stats["total"] > 0, 0.0)
    )
    province_mode_threshold_stats["no_access_pct"] = 100.0 - province_mode_threshold_stats["access_pct"]
    province_mode_threshold_stats = province_mode_threshold_stats.merge(fac_count, on="province", how="left").fillna({"facility_count": 0})
    province_mode_threshold_stats["facility_count"] = (
        pd.to_numeric(province_mode_threshold_stats["facility_count"], errors="coerce")
        .fillna(0)
        .astype(int)
    )
    pmts_path = summary_dir / "province_mode_threshold_stats.csv"
    province_mode_threshold_stats.to_csv(pmts_path, index=False)

    world_summary_path, world_outline_path = _write_world_pockets(admin1, province_summary)

    # Pareto pockets (per province)
    pareto_paths: list[Path] = []
    if PARETO_PATH.exists():
        pareto_df = _norm_pareto_csv(PARETO_PATH)
        PARETO_POCKET_DIR.mkdir(parents=True, exist_ok=True)
        for prov, df in pareto_df.groupby("province"):
            out_path = PARETO_POCKET_DIR / f"{prov}.csv"
            df.to_csv(out_path, index=False)
            pareto_paths.append(out_path)

    return out_paths, province_summary_path, choropleth_path, pmts_path, world_summary_path, world_outline_path, pareto_paths


def main() -> int:
    print("Building province population pockets...")
    province_paths, summary_path, choropleth_path, pmts_path, world_summary_path, world_outline_path, pareto_paths = build_province_pockets()
    print(f"Created {len(province_paths)} province pocket files in {PROV_POCKET_DIR}")
    print(f"Created summary pockets: {summary_path.name}, {choropleth_path.name}, {pmts_path.name}")
    print(f"Created home pockets: {world_summary_path.name}, {world_outline_path.name}")
    if pareto_paths:
        print(f"Created {len(pareto_paths)} pareto pocket files in {PARETO_POCKET_DIR}")
    if os.getenv("UPLOAD", "0") == "1":
        from vizdash.azure_config import get_blob_service_client, AZURE_BLOB_POPULATION

        client = get_blob_service_client()
        container = AZURE_BLOB_POPULATION
        for path in province_paths:
            blob_name = f"Timor-Leste/pockets/province_pop/{path.name}"
            blob_client = client.get_blob_client(container=container, blob=blob_name)
            with open(path, "rb") as f:
                blob_client.upload_blob(f, overwrite=True, timeout=600)
            print(f"Uploaded {blob_name}")
        for path, blob_name in (
            (summary_path, "Timor-Leste/pockets/summary/province_summary.csv"),
            (choropleth_path, "Timor-Leste/pockets/summary/choropleth_gdf.geojson"),
            (pmts_path, "Timor-Leste/pockets/summary/province_mode_threshold_stats.csv"),
        ):
            blob_client = client.get_blob_client(container=container, blob=blob_name)
            with open(path, "rb") as f:
                blob_client.upload_blob(f, overwrite=True, timeout=600)
            print(f"Uploaded {blob_name}")
        for path, blob_name in (
            (world_summary_path, "Timor-Leste/pockets/home/world_summary.json"),
            (world_outline_path, "Timor-Leste/pockets/home/world_outline.geojson"),
        ):
            blob_client = client.get_blob_client(container=container, blob=blob_name)
            with open(path, "rb") as f:
                blob_client.upload_blob(f, overwrite=True, timeout=600)
            print(f"Uploaded {blob_name}")
        if pareto_paths:
            for path in pareto_paths:
                blob_name = f"Timor-Leste/pockets/pareto/{path.name}"
                blob_client = client.get_blob_client(container=container, blob=blob_name)
                with open(path, "rb") as f:
                    blob_client.upload_blob(f, overwrite=True, timeout=600)
                print(f"Uploaded {blob_name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
