"""
Build and upload pockets for all countries from Azure-derived data.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import time
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

_SCRIPTS = Path(__file__).resolve().parent
_REPO = _SCRIPTS.parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from vizdash.azure_config import (
    AZURE_BLOB_BOUNDARIES,
    AZURE_BLOB_FACILITIES,
    AZURE_BLOB_ISOCHRONES,
    AZURE_BLOB_POPULATION,
    AZURE_BLOB_REPORTING,
    get_blob_service_client,
    list_blob_names,
    read_blob_as_bytes,
    read_geojson_from_blob,
)
from build_pockets import _write_world_pockets

OUT_DIR = _REPO / "data_pockets"
CRS_WGS84 = "EPSG:4326"

PROFILE_MAP = {
    "driving-car": "driving",
    "car": "driving",
    "drive": "driving",
    "foot": "walking",
    "foot-walking": "walking",
    "pedestrian": "walking",
}


def _pick_admin1_name_col(admin1: gpd.GeoDataFrame) -> str:
    for col in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"]:
        if col in admin1.columns:
            return col
    raise ValueError("Admin-1 file must contain a province name column (e.g., NAME_1).")


def _select_blob_for_country(container: str, country: str, preferred: list[str]) -> str | None:
    names = list_blob_names(container, f"{country}/")
    if not names:
        return None
    lowered = {n.lower(): n for n in names}
    for cand in preferred:
        for name in names:
            if name.lower().endswith(cand.lower()):
                return name
    return lowered.get(min(lowered.keys()))


def _copy_blob(container: str, src_blob: str, dest_blob: str):
    if src_blob == dest_blob:
        return
    data = _read_blob_bytes(container, src_blob, timeout=600)
    client = get_blob_service_client()
    blob_client = client.get_blob_client(container=container, blob=dest_blob)
    blob_client.upload_blob(data, overwrite=True, timeout=600)
    print(f"Copied {src_blob} -> {dest_blob}")


def _ensure_standard_blob_names(country: str):
    if os.getenv("SKIP_STANDARD_COPY", "0") == "1":
        return
    boundary_src = _select_blob_for_country(
        AZURE_BLOB_BOUNDARIES,
        country,
        ["geo_boundaries_admin.geojson", "_boundaries.geojson"],
    )
    if boundary_src:
        _copy_blob(
            AZURE_BLOB_BOUNDARIES,
            boundary_src,
            f"{country}/{country}_geo_boundaries_admin.geojson",
        )

    facilities_src = _select_blob_for_country(
        AZURE_BLOB_FACILITIES,
        country,
        ["current_hospitals.geojson", "_facilities_data.geojson"],
    )
    if facilities_src:
        _copy_blob(
            AZURE_BLOB_FACILITIES,
            facilities_src,
            f"{country}/{country}_current_hospitals.geojson",
        )


def _list_countries() -> list[str]:
    names = list_blob_names(AZURE_BLOB_POPULATION, "")
    prefixes = {n.split("/", 1)[0] for n in names if "/" in n}
    return sorted(prefixes)


def _pockets_prefix(country: str) -> str:
    return f"{country}/pockets"


def _retry(action, label: str, retries: int = 3, sleep_s: float = 3.0):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return action()
        except Exception as exc:
            last_err = exc
            print(f"    [RETRY] {label} failed (attempt {attempt}/{retries}): {exc}")
            if attempt < retries:
                time.sleep(sleep_s * attempt)
    raise last_err


def _read_blob_bytes(container: str, blob: str, timeout: int = 600) -> bytes:
    retries = int(os.getenv("RETRY_COUNT", "3"))
    sleep_s = float(os.getenv("RETRY_SLEEP", "3"))
    return _retry(
        lambda: read_blob_as_bytes(container, blob, timeout=timeout),
        f"read {container}/{blob}",
        retries=retries,
        sleep_s=sleep_s,
    )


def _load_population_points(country: str) -> gpd.GeoDataFrame:
    pop_blob = _select_blob_for_country(
        AZURE_BLOB_POPULATION,
        country,
        ["_population_data.parquet"],
    )
    if not pop_blob:
        raise FileNotFoundError(f"No population parquet found for {country}.")
    data = _read_blob_bytes(AZURE_BLOB_POPULATION, pop_blob, timeout=600)
    df = pd.read_parquet(BytesIO(data))

    cols = {c.lower(): c for c in df.columns}
    id_col = cols.get("id") or cols.get("pop_id") or cols.get("population_id")
    lon_col = cols.get("xcoord") or cols.get("lon") or cols.get("longitude")
    lat_col = cols.get("ycoord") or cols.get("lat") or cols.get("latitude")
    pop_col = cols.get("population") or cols.get("pop")

    if not all([id_col, lon_col, lat_col, pop_col]):
        raise ValueError(f"Population parquet missing required columns for {country}.")

    out = df.rename(columns={
        id_col: "pop_id",
        lon_col: "lon",
        lat_col: "lat",
        pop_col: "population",
    }).copy()
    out["pop_id"] = pd.to_numeric(out["pop_id"], errors="coerce").astype("Int64")
    out["lon"] = pd.to_numeric(out["lon"], errors="coerce")
    out["lat"] = pd.to_numeric(out["lat"], errors="coerce")
    out["population"] = pd.to_numeric(out["population"], errors="coerce").fillna(0)
    out = out.dropna(subset=["pop_id", "lon", "lat"]).copy()

    gdf = gpd.GeoDataFrame(
        out,
        geometry=[Point(xy) for xy in zip(out["lon"], out["lat"])],
        crs=CRS_WGS84,
    )
    return gdf


def _load_admin1(country: str) -> gpd.GeoDataFrame:
    admin_blob = _select_blob_for_country(
        AZURE_BLOB_BOUNDARIES,
        country,
        ["geo_boundaries_admin.geojson", "_boundaries.geojson"],
    )
    if not admin_blob:
        raise FileNotFoundError(f"No admin boundaries found for {country}.")
    admin1_raw = read_geojson_from_blob(AZURE_BLOB_BOUNDARIES, admin_blob).to_crs(CRS_WGS84)
    name_col = _pick_admin1_name_col(admin1_raw)
    admin1 = admin1_raw.rename(columns={name_col: "province"}).drop_duplicates(subset="province").copy()
    admin1["province"] = admin1["province"].astype(str).str.strip()
    return admin1


def _load_facilities(country: str) -> gpd.GeoDataFrame:
    fac_blob = _select_blob_for_country(
        AZURE_BLOB_FACILITIES,
        country,
        ["current_hospitals.geojson", "facilities_data.geojson"],
    )
    if not fac_blob:
        raise FileNotFoundError(f"No facilities file found for {country}.")
    return read_geojson_from_blob(AZURE_BLOB_FACILITIES, fac_blob).to_crs(CRS_WGS84)


def _parse_id_list(value) -> set[int]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return set()
    if isinstance(value, (list, tuple)):
        return {int(v) for v in value if str(v).isdigit()}
    s = str(value)
    digits = re.findall(r"\d+", s)
    return {int(v) for v in digits}


def _parse_hosp_ids(value) -> list[int]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return []
    if isinstance(value, (list, tuple)):
        return [int(v) for v in value if str(v).isdigit()]
    s = str(value).strip()
    try:
        out = ast.literal_eval(s)
        if isinstance(out, (list, tuple)):
            return [int(v) for v in out if str(v).isdigit()]
    except Exception:
        pass
    return [int(v) for v in re.findall(r"\d+", s)]


def _norm_facility_coverage(df: pd.DataFrame) -> pd.DataFrame:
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
        col_hids: "hosp_ids" if col_hids else col_hids,
    }).copy()

    out["province"] = out["province"].astype(str).str.strip()
    out["profile"] = out["profile"].astype(str).str.strip().str.lower().replace(PROFILE_MAP)
    out["range_type"] = out["range_type"].astype(str).str.strip().str.lower()
    out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
    out["num_facilities"] = pd.to_numeric(out["num_facilities"], errors="coerce").fillna(0).astype(int)
    out["coverage_pct"] = pd.to_numeric(out["coverage_pct"], errors="coerce")
    out["hosp_ids"] = out["hosp_ids"].apply(_parse_hosp_ids) if "hosp_ids" in out.columns else [[] for _ in range(len(out))]
    out["locations"] = [[] for _ in range(len(out))]
    out.dropna(subset=["province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct"], inplace=True)
    return out


_ISO_RE = re.compile(
    r"^(?P<country>[^/]+)/(?P<province>[^/]+)/(?P<iso>[^_]+)_(?P<profile>[^_]+)_(?P<range_type>[^_]+)_(?P<range_val>[^_]+)_isochrones\.geojson$",
    re.IGNORECASE,
)


def _collect_access_sets(country: str) -> dict[tuple[str, str, str, float], set[int]]:
    access_map: dict[tuple[str, str, str, float], set[int]] = {}
    iso_names = list_blob_names(AZURE_BLOB_ISOCHRONES, f"{country}/")
    for name in iso_names:
        match = _ISO_RE.match(name)
        if not match:
            continue
        province = match.group("province").strip()
        profile = PROFILE_MAP.get(match.group("profile").lower(), match.group("profile").lower())
        range_type = match.group("range_type").lower()
        try:
            range_value = float(match.group("range_val"))
        except ValueError:
            continue

        data = _read_blob_bytes(AZURE_BLOB_ISOCHRONES, name, timeout=600)
        gdf = gpd.read_file(BytesIO(data))
        if "id_with_access" not in gdf.columns:
            continue
        ids = set()
        for v in gdf["id_with_access"]:
            ids.update(_parse_id_list(v))
        key = (province, profile, range_type, range_value)
        access_map.setdefault(key, set()).update(ids)
    return access_map


def _write_province_pockets(
    country: str,
    pop_gdf: gpd.GeoDataFrame,
    admin1: gpd.GeoDataFrame,
    access_map: dict[tuple[str, str, str, float], set[int]],
) -> list[Path]:
    country_dir = OUT_DIR / country / "province_pop"
    country_dir.mkdir(parents=True, exist_ok=True)
    out_paths: list[Path] = []

    pop_with_prov = gpd.sjoin(
        pop_gdf, admin1[["province", "geometry"]], how="left", predicate="within"
    )
    pop_with_prov["province"] = pop_with_prov["province"].astype(str).str.strip()
    pop_with_prov = pop_with_prov.dropna(subset=["province"])

    for prov, prov_df in pop_with_prov.groupby("province"):
        prov_keys = [k for k in access_map.keys() if k[0] == prov]
        if not prov_keys:
            continue
        frames: list[pd.DataFrame] = []
        for _, profile, range_type, range_value in prov_keys:
            access_ids = access_map[(prov, profile, range_type, range_value)]
            df = prov_df[["pop_id", "lon", "lat", "population"]].copy()
            df["profile"] = profile
            df["range_type"] = range_type
            df["range_value"] = range_value
            df["has_access"] = df["pop_id"].isin(access_ids)
            df["color"] = df["has_access"].apply(lambda v: [0, 200, 0] if v else [255, 0, 0])
            frames.append(df[[
                "lon", "lat", "color", "profile",
                "range_type", "range_value", "population", "has_access",
            ]])
        if not frames:
            continue
        out = pd.concat(frames, ignore_index=True)
        out_path = country_dir / f"{prov}.csv"
        out.to_csv(out_path, index=False)
        out_paths.append(out_path)
    return out_paths


def _build_summary_pockets(
    country: str,
    admin1: gpd.GeoDataFrame,
    facilities: gpd.GeoDataFrame,
    province_paths: list[Path],
) -> tuple[Path, Path, Path, Path, Path]:
    summary_dir = OUT_DIR / country / "summary"
    home_dir = OUT_DIR / country / "home"
    summary_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)

    pocket_frames = []
    for path in province_paths:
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

    fac_joined = gpd.sjoin(facilities, admin1[["province", "geometry"]], how="left", predicate="within")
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

    return province_summary_path, choropleth_path, pmts_path, world_summary_path, world_outline_path


def _download_existing_province_pockets(country: str) -> list[Path]:
    prefix = f"{_pockets_prefix(country)}/province_pop/"
    names = list_blob_names(AZURE_BLOB_POPULATION, prefix)
    if not names:
        return []
    out_dir = OUT_DIR / country / "province_pop"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_paths: list[Path] = []
    for name in names:
        raw = _read_blob_bytes(AZURE_BLOB_POPULATION, name, timeout=600)
        filename = name.split("/")[-1]
        out_path = out_dir / filename
        out_path.write_bytes(raw)
        out_paths.append(out_path)
    return out_paths


def _build_pareto_pockets(country: str) -> list[Path]:
    pareto_dir = OUT_DIR / country / "pareto"
    pareto_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    written: set[str] = set()

    names = [
        n for n in list_blob_names(AZURE_BLOB_REPORTING, f"{country}/")
        if n.lower().endswith("_facility_coverage.csv")
    ]
    for name in names:
        data = _read_blob_bytes(AZURE_BLOB_REPORTING, name, timeout=600)
        df = pd.read_csv(BytesIO(data))
        df = _norm_facility_coverage(df)
        if df.empty:
            continue
        province = df["province"].iloc[0]
        out_path = pareto_dir / f"{province}.csv"
        write_header = province not in written
        df.to_csv(out_path, index=False, mode="w" if write_header else "a", header=write_header)
        written.add(province)
        if out_path not in paths:
            paths.append(out_path)
    return paths


def _upload_folder(country: str, folder: Path, blob_prefix: str):
    client = get_blob_service_client()
    retries = int(os.getenv("RETRY_COUNT", "3"))
    sleep_s = float(os.getenv("RETRY_SLEEP", "3"))
    for path in sorted(folder.glob("*")):
        blob_name = f"{country}/pockets/{blob_prefix}/{path.name}"
        blob_client = client.get_blob_client(container=AZURE_BLOB_POPULATION, blob=blob_name)

        def _do_upload():
            with open(path, "rb") as f:
                blob_client.upload_blob(f, overwrite=True, timeout=600)

        _retry(_do_upload, f"upload {blob_name}", retries=retries, sleep_s=sleep_s)
        print(f"Uploaded {blob_name}")


def build_country_pockets(country: str):
    print(f"[{country}] Loading admin boundaries...")
    admin1 = _load_admin1(country)
    print(f"[{country}] Loading facilities...")
    facilities = _load_facilities(country)
    print(f"[{country}] Loading population points...")
    pop_gdf = _load_population_points(country)
    print(f"[{country}] Collecting access sets from isochrones...")
    access_map = _collect_access_sets(country)
    print(f"[{country}] Writing province pockets...")
    province_paths = _write_province_pockets(country, pop_gdf, admin1, access_map)

    if not province_paths:
        raise ValueError(f"No province pockets created for {country}.")

    print(f"[{country}] Building summary/home pockets...")
    summary_path, choropleth_path, pmts_path, world_summary_path, world_outline_path = _build_summary_pockets(
        country, admin1, facilities, province_paths
    )

    pareto_paths: list[Path] = []
    if os.getenv("SKIP_PARETO", "0") != "1":
        print(f"[{country}] Building pareto pockets...")
        pareto_paths = _build_pareto_pockets(country)

    if os.getenv("UPLOAD", "1") == "1":
        _upload_folder(country, OUT_DIR / country / "province_pop", "province_pop")
        _upload_folder(country, OUT_DIR / country / "summary", "summary")
        _upload_folder(country, OUT_DIR / country / "home", "home")
        if pareto_paths:
            _upload_folder(country, OUT_DIR / country / "pareto", "pareto")

    return {
        "province": len(province_paths),
        "pareto": len(pareto_paths),
        "summary": [summary_path, choropleth_path, pmts_path],
        "home": [world_summary_path, world_outline_path],
    }


def main() -> int:
    pareto_only = os.getenv("PARETO_ONLY", "0") == "1"
    summary_from_existing = os.getenv("SUMMARY_FROM_EXISTING", "0") == "1"
    countries_env = os.getenv("COUNTRIES", "").strip()
    if countries_env:
        countries = [c.strip() for c in countries_env.split(",") if c.strip()]
    else:
        countries = _list_countries()

    print(f"Building pockets for {len(countries)} countries...")
    for country in countries:
        try:
            if summary_from_existing:
                print(f"[{country}] Ensuring standard blob names...")
                _ensure_standard_blob_names(country)
                print(f"[{country}] Loading admin boundaries...")
                admin1 = _load_admin1(country)
                print(f"[{country}] Loading facilities...")
                facilities = _load_facilities(country)
                print(f"[{country}] Downloading existing province pockets...")
                province_paths = _download_existing_province_pockets(country)
                if not province_paths:
                    raise ValueError(f"No existing province pockets found for {country}.")
                print(f"[{country}] Building summary/home pockets from province pockets...")
                _build_summary_pockets(country, admin1, facilities, province_paths)
                if os.getenv("UPLOAD", "1") == "1":
                    _upload_folder(country, OUT_DIR / country / "summary", "summary")
                    _upload_folder(country, OUT_DIR / country / "home", "home")
            elif pareto_only:
                print(f"[{country}] Building pareto pockets only...")
                pareto_paths = _build_pareto_pockets(country)
                if os.getenv("UPLOAD", "1") == "1" and pareto_paths:
                    _upload_folder(country, OUT_DIR / country / "pareto", "pareto")
            else:
                build_country_pockets(country)
        except Exception as exc:
            print(f"[{country}] ERROR: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
