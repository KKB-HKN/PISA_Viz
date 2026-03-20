"""
Data Loading Module - Handles loading data from Azure Blob Storage or local files
"""
import pandas as pd
import geopandas as gpd
import numpy as np
from io import BytesIO
import ast
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
import time
import pickle
import os
from pathlib import Path

try:
    from .azure_config import (
        AZURE_STORAGE_CONTAINER_DATA,
        AZURE_BLOB_BOUNDARIES,
        AZURE_BLOB_FACILITIES,
        AZURE_BLOB_POPULATION,
        AZURE_BLOB_OPTIMIZATION,
        read_geojson_from_blob,
        read_csv_from_blob,
    )
    USE_AZURE_BLOB = True
except Exception:
    USE_AZURE_BLOB = False
    # Set defaults if import fails
    AZURE_BLOB_BOUNDARIES = "boundaries-data"
    AZURE_BLOB_FACILITIES = "facilities-data"
    AZURE_BLOB_POPULATION = "population-data"
    AZURE_BLOB_OPTIMIZATION = "optimization"

try:
    from .data_cache import (
        CACHE_DIR,
        get_cache_key,
        is_cache_valid,
        save_cache,
        load_cache,
        compute_aggregated_stats
    )
    CACHE_AVAILABLE = True
except Exception:
    CACHE_AVAILABLE = False
    print("Warning: Cache module not available, data caching disabled")
    CACHE_DIR = Path("./data_cache")


def _get_container_for_file(filename: str) -> str:
    """Determine the correct blob container based on filename (matching notebook strategy)"""
    filename_lower = filename.lower()
    
    # Boundaries
    if "boundaries" in filename_lower or "admin" in filename_lower:
        return AZURE_BLOB_BOUNDARIES if USE_AZURE_BLOB else "boundaries-data"
    
    # Facilities
    if "facilities" in filename_lower or "hospitals" in filename_lower or "current" in filename_lower:
        return AZURE_BLOB_FACILITIES if USE_AZURE_BLOB else "facilities-data"
    
    # Population
    if "population" in filename_lower or "pop_with" in filename_lower or "pop_without" in filename_lower:
        return AZURE_BLOB_POPULATION if USE_AZURE_BLOB else "population-data"
    
    # Optimization/Pareto
    if "coverage" in filename_lower or "pareto" in filename_lower or "optimization" in filename_lower:
        return AZURE_BLOB_OPTIMIZATION if USE_AZURE_BLOB else "optimization"
    
    # Default to boundaries-data (legacy fallback)
    return AZURE_STORAGE_CONTAINER_DATA if USE_AZURE_BLOB else "data"

def load_geojson(filename: str):
    """Load GeoJSON file from local cache first, then blob storage, then local file
    Tries local cache first for faster loading"""
    import sys
    print(f"  [LOAD] Attempting to load {filename}...")
    sys.stdout.flush()
    
    # Try local cache first (fastest)
    cache_dir = Path("/home/data_cache") if os.path.exists("/home") else Path("./data_cache")
    cache_path = cache_dir / filename
    if cache_path.exists():
        try:
            print(f"  [CACHE] Loading {filename} from local cache ({cache_path})...")
            sys.stdout.flush()
            result = gpd.read_file(cache_path).to_crs("EPSG:4326")
            print(f"  [OK] Loaded {len(result)} records from cache")
            sys.stdout.flush()
            return result
        except Exception as e:
            print(f"  [CACHE ERROR] Cache file corrupted: {e}")
            sys.stdout.flush()
    
    # Fallback to blob storage
    if USE_AZURE_BLOB:
        try:
            container_name = _get_container_for_file(filename)
            print(f"  [BLOB] Attempting blob storage: container='{container_name}'")
            sys.stdout.flush()
            # Try with Timor-Leste/ prefix first (matching notebook structure)
            blob_paths = [f"Timor-Leste/{filename}", filename]
            
            for blob_path in blob_paths:
                try:
                    print(f"  [BLOB] Trying path: {blob_path}...")
                    sys.stdout.flush()
                    result = read_geojson_from_blob(container_name, blob_path)
                    print(f"  [OK] Loaded {len(result)} records from blob storage")
                    sys.stdout.flush()
                    return result
                except Exception as e:
                    error_msg = str(e)
                    print(f"  [BLOB ERROR] Failed to load {blob_path}: {error_msg[:200]}")
                    sys.stdout.flush()
                    if blob_path == blob_paths[-1]:  # Last attempt
                        raise e
                    print(f"  [BLOB] Trying alternative path...")
                    sys.stdout.flush()
                    continue
        except Exception as e:
            error_msg = str(e)
            print(f"  [BLOB FATAL] All blob paths failed: {error_msg[:200]}")
            sys.stdout.flush()
            try:
                print(f"  [LOCAL] Trying local file as last resort...")
                sys.stdout.flush()
                result = gpd.read_file(filename).to_crs("EPSG:4326")
                print(f"  [OK] Loaded {len(result)} records from local file")
                sys.stdout.flush()
                return result
            except Exception as local_e:
                print(f"  [LOCAL ERROR] Local file also failed: {local_e}")
                sys.stdout.flush()
                print(f"  [WARNING] Returning empty GeoDataFrame for {filename}")
                sys.stdout.flush()
                return gpd.GeoDataFrame()
    else:
        try:
            print(f"  [LOCAL] Azure blob disabled, loading from local file...")
            sys.stdout.flush()
            result = gpd.read_file(filename).to_crs("EPSG:4326")
            print(f"  [OK] Loaded {len(result)} records from local file")
            sys.stdout.flush()
            return result
        except Exception as e:
            print(f"  [LOCAL ERROR] Error loading local file {filename}: {e}")
            sys.stdout.flush()
            return gpd.GeoDataFrame()


def load_csv(filename: str):
    """Load CSV file from local cache first, then blob storage, then local file
    Tries local cache first for faster loading"""
    # Try local cache first (fastest)
    cache_dir = Path("/home/data_cache") if os.path.exists("/home") else Path("./data_cache")
    cache_path = cache_dir / filename
    if cache_path.exists():
        try:
            print(f"  Loading {filename} from local cache...")
            return pd.read_csv(cache_path)
        except Exception as e:
            print(f"  Cache file corrupted, trying blob storage: {e}")

    # Prefer local file for pareto dataset to avoid empty blob fallback
    if filename == "facility_coverage_with_locations.csv":
        try:
            print(f"  Loading {filename} from local file...")
            return normalize_pareto_csv(pd.read_csv(filename))
        except Exception as e:
            print(f"  Local pareto file not available: {e}")
            for alt in [Path("/home/site/wwwroot") / filename, Path("/home") / filename]:
                try:
                    if alt.exists():
                        print(f"  Loading {filename} from {alt}...")
                        return normalize_pareto_csv(pd.read_csv(alt))
                except Exception:
                    continue
    
    # Fallback to blob storage
    if USE_AZURE_BLOB:
        try:
            container_name = _get_container_for_file(filename)
            # Try with Timor-Leste/ prefix first
            blob_paths = [f"Timor-Leste/{filename}", filename]
            
            for blob_path in blob_paths:
                try:
                    print(f"  Loading {blob_path} from blob storage container '{container_name}'...")
                    df = read_csv_from_blob(container_name, blob_path)
                    if filename == "facility_coverage_with_locations.csv":
                        return normalize_pareto_csv(df)
                    return df
                except Exception as e:
                    if blob_path == blob_paths[-1]:
                        raise e
                    print(f"  Trying alternative path...")
                    continue
        except Exception as e:
            print(f"Error loading {filename} from blob: {e}, trying local file...")
            try:
                df = pd.read_csv(filename)
                if filename == "facility_coverage_with_locations.csv":
                    return normalize_pareto_csv(df)
                return df
            except Exception:
                print(f"  Local file also failed, returning empty DataFrame")
                return pd.DataFrame()
    else:
        try:
            df = pd.read_csv(filename)
            if filename == "facility_coverage_with_locations.csv":
                return normalize_pareto_csv(df)
            return df
        except Exception as e:
            print(f"  Error loading local file {filename}: {e}")
            return pd.DataFrame()


def normalize_population_columns(df: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Normalize population dataset columns"""
    cols = {c.lower(): c for c in df.columns}
    prof = cols.get("profile") or cols.get("mode") or cols.get("transport") or cols.get("transport_mode")
    rtype = cols.get("range_type") or cols.get("type") or cols.get("metric") or cols.get("rangeunit") or cols.get("range_units")
    rvalue = cols.get("range_value") or cols.get("value") or cols.get("range") or cols.get("threshold")
    pop = cols.get("population") or cols.get("pop") or cols.get("people")

    for must in [prof, rtype, rvalue, pop, "geometry"]:
        if must is None and must != "geometry":
            raise ValueError("Population file missing required columns: profile/range_type/range_value/population")

    mapping = {prof: "profile", rtype: "range_type", rvalue: "range_value", pop: "population"}
    out = df.rename(columns=mapping).copy()

    out["profile"] = (
        out["profile"].astype(str).str.strip().str.lower()
        .replace({"driving-car": "driving", "car": "driving", "drive": "driving",
                  "foot": "walking", "foot-walking": "walking", "pedestrian": "walking"})
    )
    out["range_type"] = (
        out["range_type"].astype(str).str.strip().str.lower()
        .replace({"mins": "time", "minute": "time", "minutes": "time", "time (min)": "time",
                  "time_min": "time", "time_minute": "time", "sec": "time", "second": "time",
                  "seconds": "time", "time (s)": "time", "time_sec": "time",
                  "km": "distance", "kms": "distance", "kilometer": "distance", "kilometers": "distance"})
    )
    out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
    out["population"] = pd.to_numeric(out["population"], errors="coerce").fillna(0)
    return out


def filter_population(df: gpd.GeoDataFrame, mode: str, kind: str, value_seconds: float) -> gpd.GeoDataFrame:
    """Filter population by mode, kind (time/distance), and value"""
    if df is None or len(df) == 0:
        return df
    mode_ok = (df["profile"] == ("walking" if mode == "walking" else "driving"))
    if kind == "time":
        allowed = {float(value_seconds), float(value_seconds) / 60.0}
        return df[mode_ok & (df["range_type"] == "time") & (df["range_value"].isin(allowed))].copy()
    return df[mode_ok & (df["range_type"] == "distance") & (df["range_value"] == float(value_seconds))].copy()


def parse_hosp_ids(v):
    """Parse hospital IDs from string"""
    if pd.isna(v):
        return []
    s = str(v).strip()
    try:
        out = ast.literal_eval(s)
        if isinstance(out, (list, tuple)):
            return [int(x) for x in out]
    except Exception:
        pass
    return [int(x) for x in re.split(r"[;,]\s*", s) if x.strip().isdigit()]


def parse_locations(v):
    """Parse location coordinates from string"""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return []
    if isinstance(v, (list, tuple)):
        cleaned = []
        for p in v:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                try:
                    cleaned.append((float(p[0]), float(p[1])))
                except Exception:
                    continue
        return cleaned

    s = str(v).strip()
    s = re.sub(r"(?:np\.|numpy\.)?float(?:16|32|64)?\s*\(", "(", s)
    try:
        out = ast.literal_eval(s)
        if isinstance(out, (list, tuple)):
            cleaned = []
            for p in out:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    lon, lat = float(p[0]), float(p[1])
                    cleaned.append((lon, lat))
            return cleaned
    except Exception:
        return []
    return []


def normalize_pareto_csv(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize Pareto CSV columns"""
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

    missing = [n for n, v in {
        "province": col_prov, "profile": col_prof, "range_type": col_rtyp, "range_value": col_rval,
        "num_facilities": col_nf, "coverage_pct": col_pct, "hosp_ids": col_hids, "locations": col_locs
    }.items() if v is None]
    if missing:
        raise ValueError(f"Pareto CSV missing required columns: {', '.join(missing)}")

    out = df.rename(columns={
        col_prov: "province", col_prof: "profile", col_rtyp: "range_type", col_rval: "range_value",
        col_nf: "num_facilities", col_pct: "coverage_pct", col_hids: "hosp_ids", col_locs: "locations",
    }).copy()

    out["province"] = out["province"].astype(str).str.strip()
    out["profile"] = out["profile"].astype(str).str.lower().replace(
        {"driving-car": "driving", "car": "driving", "foot-walking": "walking", "foot": "walking"})
    out["range_type"] = out["range_type"].astype(str).str.lower().replace({
        "mins": "time", "minute": "time", "minutes": "time", "time (min)": "time",
        "time_min": "time", "time_minute": "time", "sec": "time", "second": "time",
        "seconds": "time", "time (s)": "time", "time_sec": "time",
        "km": "distance", "kms": "distance", "kilometer": "distance", "kilometers": "distance"
    })
    out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
    out["num_facilities"] = pd.to_numeric(out["num_facilities"], errors="coerce")
    out["coverage_pct"] = pd.to_numeric(out["coverage_pct"], errors="coerce")

    out["locations"] = out["locations"].astype("string").fillna("")
    out["hosp_ids"] = out["hosp_ids"].map(parse_hosp_ids)
    out["locations"] = out["locations"].map(parse_locations)

    out.dropna(subset=["province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct"], inplace=True)
    return out


def _load_cached_summary():
    """Load cached summary if available to avoid loading large population files."""
    if not CACHE_AVAILABLE:
        return None
    try:
        # Search cache files in multiple locations
        candidate_dirs = [CACHE_DIR, Path("./data_cache"), Path("/home/site/wwwroot/data_cache")]
        cache_files = []
        for d in candidate_dirs:
            if d.exists():
                cache_files.extend(list(d.glob("cache_*.pkl")))
        # Pick the most recent cache file
        cache_files = sorted(cache_files, key=lambda p: p.stat().st_mtime, reverse=True)
        if not cache_files:
            return None
        cache_path = cache_files[0]
        with open(cache_path, "rb") as f:
            cache_data = pickle.load(f)
        if not isinstance(cache_data, dict):
            return None
        province_summary = cache_data.get("province_summary")
        aggregated_stats = cache_data.get("aggregated_stats", {})
        if province_summary is None or not isinstance(province_summary, pd.DataFrame) or province_summary.empty:
            return None
        print(f"  [CACHE] Using cached summary from {cache_path.name}")
        return {"province_summary": province_summary, "aggregated_stats": aggregated_stats}
    except Exception as e:
        print(f"  [CACHE ERROR] Failed to load cached summary: {e}")
        return None


def load_all_data():
    """Load all data files and return processed dataframes with caching and parallel loading"""
    print("Loading data files...")
    start_time = time.time()
    cached_stats = None
    
    # Attempt to use cached summary to avoid loading huge GeoJSON files
    prefer_cache_only = bool(os.getenv("PREFER_CACHE_SUMMARY", "1") == "1") and os.path.exists("/home")
    cached_summary = _load_cached_summary() if prefer_cache_only else None
    
    # Load admin boundaries and facilities first (small files)
    print("  Loading core files...")
    load_start = time.time()
    
    # Use a single worker to reduce memory spikes during load
    with ThreadPoolExecutor(max_workers=1) as executor:
        future_admin = executor.submit(load_geojson, "Timor-Leste_geo_boundaries_admin.geojson")
        future_facilities = executor.submit(load_geojson, "Timor-Leste_current_hospitals.geojson")
        admin1_raw = future_admin.result()
        current_fac = future_facilities.result()
    
    print(f"  Core files loaded in {time.time() - load_start:.2f}s")
    
    # Load boundaries
    # admin1_raw = load_geojson("Timor-Leste_geo_boundaries_admin.geojson")
    
    _name_col = None
    for c in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"]:
        if c in admin1_raw.columns:
            _name_col = c
            break
    if _name_col is None:
        raise ValueError("Admin-1 file must contain a province name column (e.g., NAME_1).")
    
    admin1 = (
        admin1_raw
        .rename(columns={_name_col: "province"})
        .drop_duplicates(subset="province")
        .copy()
    )
    admin1["province"] = admin1["province"].astype(str).str.strip()
    
    _admin1_m = admin1.to_crs(3857)
    admin1["area_km2"] = (_admin1_m.geometry.area / 1e6).round(2)
    
    # If cached summary is available, skip heavy population loads
    if cached_summary:
        province_summary = cached_summary["province_summary"].copy()
        if "province" not in province_summary.columns:
            province_summary.rename(columns={"prov_name": "province"}, inplace=True, errors="ignore")
        province_summary["province"] = province_summary["province"].astype(str).str.strip()
        
        # Ensure totals and percentages exist
        if "total" not in province_summary.columns:
            province_summary["total"] = province_summary.get("pop_with_access", 0) + province_summary.get("pop_without_access", 0)
        if "access_pct" not in province_summary.columns:
            denom = province_summary["total"].replace(0, pd.NA)
            province_summary["access_pct"] = (province_summary.get("pop_with_access", 0) / denom).fillna(0) * 100
        if "no_access_pct" not in province_summary.columns:
            province_summary["no_access_pct"] = (100 - province_summary["access_pct"]).round(2)
        
        # Facility counts from cached summary or recompute if missing
        if "facility_count" not in province_summary.columns:
            for df in (current_fac, admin1):
                if isinstance(df, (pd.DataFrame, gpd.GeoDataFrame)):
                    for col in ("index_left", "index_right"):
                        if col in df.columns:
                            df.drop(columns=[col], inplace=True, errors="ignore")
            fac_joined = gpd.sjoin(current_fac, admin1[["province", "geometry"]], how="left", predicate="within")
            fac_count = fac_joined.groupby("province", as_index=False).size().rename(columns={"size": "facility_count"})
            province_summary = province_summary.merge(fac_count, on="province", how="left").fillna({"facility_count": 0})
        
        # Merge with area for display
        province_summary = province_summary.merge(admin1[["province", "area_km2"]], on="province", how="left")
        choropleth_gdf = admin1.merge(province_summary, on="province", how="left")
        
        # Load pareto data even in summary-only mode (needed on province page)
        try:
            pareto_df_raw = load_csv("facility_coverage_with_locations.csv")
            pareto_df = normalize_pareto_csv(pareto_df_raw)
        except Exception:
            pareto_df = pd.DataFrame()

        result = {
            "admin1": admin1,
            "current_fac": current_fac,
            "access_gdf": gpd.GeoDataFrame(),  # skipped for memory
            "no_access_gdf": gpd.GeoDataFrame(),
            "pop_all": gpd.GeoDataFrame(),
            "province_summary": province_summary,
            "choropleth_gdf": choropleth_gdf,
            "pareto_df": pareto_df,
            "province_mode_threshold_stats": pd.DataFrame(),
            "_cached_stats": cached_summary.get("aggregated_stats", {}),
        }
        print("  [CACHE] Loaded summary-only mode to avoid memory spikes.")
        return result

    # If explicitly told to avoid full loads, return a lightweight shell
    if prefer_cache_only and os.getenv("SKIP_FULL_LOAD_IF_NO_CACHE", "0") == "1":
        # Build a minimal province summary with facility counts only
        for df in (current_fac, admin1):
            if isinstance(df, (pd.DataFrame, gpd.GeoDataFrame)):
                for col in ("index_left", "index_right"):
                    if col in df.columns:
                        df.drop(columns=[col], inplace=True, errors="ignore")
        fac_joined = gpd.sjoin(current_fac, admin1[["province", "geometry"]], how="left", predicate="within")
        fac_count = fac_joined.groupby("province", as_index=False).size().rename(columns={"size": "facility_count"})
        province_summary = admin1[["province"]].copy()
        province_summary = province_summary.merge(fac_count, on="province", how="left").fillna({"facility_count": 0})
        province_summary["pop_with_access"] = 0.0
        province_summary["pop_without_access"] = 0.0
        province_summary["total"] = 0.0
        province_summary["access_pct"] = 0.0
        province_summary["no_access_pct"] = 0.0
        province_summary = province_summary.merge(admin1[["province", "area_km2"]], on="province", how="left")
        choropleth_gdf = admin1.merge(province_summary, on="province", how="left")

        # Pareto data is still useful in province view
        try:
            pareto_df_raw = load_csv("facility_coverage_with_locations.csv")
            pareto_df = normalize_pareto_csv(pareto_df_raw)
        except Exception:
            pareto_df = pd.DataFrame()

        result = {
            "admin1": admin1,
            "current_fac": current_fac,
            "access_gdf": gpd.GeoDataFrame(),
            "no_access_gdf": gpd.GeoDataFrame(),
            "pop_all": gpd.GeoDataFrame(),
            "province_summary": province_summary,
            "choropleth_gdf": choropleth_gdf,
            "pareto_df": pareto_df,
            "province_mode_threshold_stats": pd.DataFrame(),
            "_cached_stats": {},
        }
        print("  [CACHE] Skipping full load (no cache). Returning minimal dataset.")
        return result
    
    # Load population datasets (heavy) only if cache summary not available
    access_gdf = load_geojson("Timor-Leste_pop_with_access.geojson")
    try:
        no_access_gdf = load_geojson("Timor-Leste_pop_without_access.geojson")
    except Exception:
        no_access_gdf = gpd.GeoDataFrame(
            columns=[*access_gdf.drop(columns=["geometry"]).columns, "geometry"],
            geometry="geometry",
            crs="EPSG:4326"
        )
    
    access_gdf = normalize_population_columns(access_gdf)
    no_access_gdf = normalize_population_columns(no_access_gdf) if len(no_access_gdf) else no_access_gdf
    
    # 30 min driving slice for choropleth
    access_30min = filter_population(access_gdf, mode="driving", kind="time", value_seconds=1800)
    noacc_30min = filter_population(no_access_gdf, mode="driving", kind="time", value_seconds=1800) if len(no_access_gdf) else no_access_gdf
    
    # Clean up spatial join columns
    for df in (access_30min, noacc_30min, admin1):
        if isinstance(df, (pd.DataFrame, gpd.GeoDataFrame)):
            for col in ("index_left", "index_right"):
                if col in df.columns:
                    df.drop(columns=[col], inplace=True, errors="ignore")
    
    # Spatial joins
    access_joined = gpd.sjoin(access_30min, admin1[["province", "geometry"]], how="left", predicate="within") if len(access_30min) else access_30min
    no_access_joined = gpd.sjoin(noacc_30min, admin1[["province", "geometry"]], how="left", predicate="within") if len(noacc_30min) else noacc_30min
    
    # Summaries
    if len(access_joined):
        access_joined["pop_with_access"] = access_joined["population"]
        access_stats = access_joined.groupby("province", as_index=False)["pop_with_access"].sum()
    else:
        access_stats = pd.DataFrame(columns=["province", "pop_with_access"])
    
    if len(no_access_joined):
        no_access_joined["pop_without_access"] = no_access_joined["population"]
        no_access_stats = no_access_joined.groupby("province", as_index=False)["pop_without_access"].sum()
    else:
        no_access_stats = pd.DataFrame(columns=["province", "pop_without_access"])
    
    summary = pd.merge(access_stats, no_access_stats, on="province", how="outer").fillna(0)
    summary["total"] = summary.get("pop_with_access", 0) + summary.get("pop_without_access", 0)
    summary["access_pct"] = ((summary["pop_with_access"] / summary["total"]).replace([pd.NA, pd.NaT], 0).fillna(0) * 100).round(2)
    summary["no_access_pct"] = (100 - summary["access_pct"]).round(2)
    
    # Load facilities (already loaded in parallel)
    # current_fac = load_geojson("Timor-Leste_current_hospitals.geojson")
    
    for df in (current_fac, admin1):
        if isinstance(df, (pd.DataFrame, gpd.GeoDataFrame)):
            for col in ("index_left", "index_right"):
                if col in df.columns:
                    df.drop(columns=[col], inplace=True, errors="ignore")
    
    fac_joined = gpd.sjoin(current_fac, admin1[["province", "geometry"]], how="left", predicate="within")
    fac_count = fac_joined.groupby("province", as_index=False).size().rename(columns={"size": "facility_count"})
    
    # Final summary
    province_summary = (
        summary.merge(fac_count, on="province", how="left")
        .merge(admin1[["province", "area_km2"]], on="province", how="left")
        .fillna({"facility_count": 0})
    )
    
    choropleth_gdf = admin1.merge(province_summary, on="province", how="left")
    
    # Prepare population for PyDeck
    if len(access_gdf):
        access_gdf = access_gdf.copy()
        access_gdf["color"] = [[0, 200, 0]] * len(access_gdf)
        access_gdf["has_access"] = True
    
    if len(no_access_gdf):
        no_access_gdf = no_access_gdf.copy()
        no_access_gdf["color"] = [[255, 0, 0]] * len(no_access_gdf)
        no_access_gdf["has_access"] = False
    
    pop_all = pd.concat(
        [df for df in [access_gdf, no_access_gdf] if df is not None and len(df)],
        ignore_index=True
    ) if (len(access_gdf) or len(no_access_gdf)) else gpd.GeoDataFrame(
        columns=["geometry", "color", "profile", "range_type", "range_value", "population", "has_access"],
        geometry="geometry", crs="EPSG:4326"
    )
    
    if len(pop_all) and isinstance(pop_all, gpd.GeoDataFrame):
        pop_all["lon"] = pop_all.geometry.x
        pop_all["lat"] = pop_all.geometry.y
    
    # Compute province_mode_threshold_stats for dynamic stats lookup
    province_mode_threshold_stats = pd.DataFrame()
    if len(pop_all):
        # Clean up spatial join columns
        for df in (pop_all, admin1):
            if isinstance(df, (pd.DataFrame, gpd.GeoDataFrame)):
                for col in ("index_left", "index_right"):
                    if col in df.columns:
                        df.drop(columns=[col], inplace=True, errors="ignore")
        
        # Join population with provinces
        pop_base = pop_all[["geometry", "color", "profile", "range_type", "range_value", "population", "has_access"]].copy()
        pop_joined_all = gpd.sjoin(pop_base, admin1[["province", "geometry"]], how="left", predicate="within")
        
        # Normalize columns
        pop_joined_all["province"] = pop_joined_all["province"].astype(str).str.strip()
        pop_joined_all["profile"] = pop_joined_all["profile"].astype(str).str.strip().str.lower()
        pop_joined_all["range_type"] = pop_joined_all["range_type"].astype(str).str.strip().str.lower()
        pop_joined_all["range_value"] = pd.to_numeric(pop_joined_all["range_value"], errors="coerce")
        pop_joined_all["population"] = pd.to_numeric(pop_joined_all["population"], errors="coerce").fillna(0)
        pop_joined_all["has_access"] = pop_joined_all["has_access"].astype(bool)
        
        # Drop rows with missing required fields
        pop_joined_all = pop_joined_all.dropna(subset=["province", "profile", "range_type", "range_value"])
        
        # Group by province, profile, range_type, range_value, has_access
        grp = (
            pop_joined_all.groupby(["province", "profile", "range_type", "range_value", "has_access"], as_index=False)["population"]
            .sum()
        )
        
        # Pivot to get pop_with_access and pop_without_access columns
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
        
        # Ensure both True and False columns exist
        if True not in piv.columns:
            piv[True] = 0.0
        if False not in piv.columns:
            piv[False] = 0.0
        
        # Rename and compute totals
        province_mode_threshold_stats = piv.rename(columns={True: "pop_with_access", False: "pop_without_access"}).copy()
        province_mode_threshold_stats["total"] = province_mode_threshold_stats["pop_with_access"] + province_mode_threshold_stats["pop_without_access"]
        province_mode_threshold_stats["access_pct"] = np.where(
            province_mode_threshold_stats["total"] > 0,
            100.0 * province_mode_threshold_stats["pop_with_access"] / province_mode_threshold_stats["total"],
            0.0,
        )
        province_mode_threshold_stats["no_access_pct"] = 100.0 - province_mode_threshold_stats["access_pct"]
        
        # Merge with facility counts
        province_mode_threshold_stats = province_mode_threshold_stats.merge(fac_count, on="province", how="left").fillna({"facility_count": 0})
        province_mode_threshold_stats["facility_count"] = pd.to_numeric(province_mode_threshold_stats["facility_count"], errors="coerce").fillna(0).astype(int)
    else:
        province_mode_threshold_stats = pd.DataFrame(
            columns=[
                "province", "profile", "range_type", "range_value",
                "pop_with_access", "pop_without_access", "total",
                "access_pct", "no_access_pct", "facility_count",
            ]
        )
    
    # Drop heavy geometry and unused frames to reduce memory footprint
    if len(pop_all):
        try:
            pop_all = pop_all.drop(columns=["geometry"], errors="ignore")
            pop_all["profile"] = pop_all["profile"].astype("category")
            pop_all["range_type"] = pop_all["range_type"].astype("category")
            pop_all["range_value"] = pd.to_numeric(pop_all["range_value"], errors="coerce").astype("float32")
            pop_all["population"] = pd.to_numeric(pop_all["population"], errors="coerce").fillna(0).astype("float32")
            pop_all["has_access"] = pop_all["has_access"].astype(bool)
            pop_all["lon"] = pd.to_numeric(pop_all["lon"], errors="coerce").astype("float32")
            pop_all["lat"] = pd.to_numeric(pop_all["lat"], errors="coerce").astype("float32")
        except Exception:
            pass

    access_gdf = gpd.GeoDataFrame()
    no_access_gdf = gpd.GeoDataFrame()

    # Load Pareto CSV
    try:
        pareto_df_raw = load_csv("facility_coverage_with_locations.csv")
        pareto_df = normalize_pareto_csv(pareto_df_raw)
    except Exception as e:
        print(f"Warning: Could not load Pareto CSV: {e}")
        pareto_df = pd.DataFrame()
    
    load_time = time.time() - start_time
    print(f"Data loading complete in {load_time:.2f}s!")
    
    result = {
        "admin1": admin1,
        "current_fac": current_fac,
        "access_gdf": access_gdf,
        "no_access_gdf": no_access_gdf,
        "pop_all": pop_all,
        "province_summary": province_summary,
        "choropleth_gdf": choropleth_gdf,
        "pareto_df": pareto_df,
        "province_mode_threshold_stats": province_mode_threshold_stats,  # New: dynamic stats by mode/threshold
    }
    
    # Compute and cache aggregated statistics (or use cached if available)
    if CACHE_AVAILABLE:
        try:
            cache_key = get_cache_key()
            if cached_stats:
                # Use cached stats if available
                aggregated_stats = cached_stats
                print(f"Using cached aggregated stats")
            else:
                # Compute new stats
                aggregated_stats = compute_aggregated_stats(result)
                save_cache(cache_key, result, aggregated_stats)
                print(f"Aggregated stats computed and cached")
            
            # Attach aggregated stats to result for quick access
            result["_cached_stats"] = aggregated_stats
        except Exception as e:
            print(f"Warning: Could not cache aggregated stats: {e}")
            # Compute stats anyway if caching fails
            try:
                result["_cached_stats"] = compute_aggregated_stats(result)
            except Exception:
                pass
    
    return result

