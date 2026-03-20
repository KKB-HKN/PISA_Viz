"""
Timor-Leste Healthcare Visualization - Main Application
Azure-ready Dash application
"""
import os
import re
import ast
from pathlib import Path
from flask import send_from_directory, jsonify, request, send_file
import mimetypes
from urllib.parse import quote

import pandas as pd
import numpy as np
import geopandas as gpd
import json
import base64
import time
from io import BytesIO
import pydeck as pdk
import plotly.express as px
import plotly.graph_objects as go
from dash import Dash, dcc, html, Input, Output, State, callback_context, no_update, dash_table as dt
from dash.exceptions import PreventUpdate
import dash_bootstrap_components as dbc
from shapely.geometry import MultiPolygon, Polygon

try:
    import pyogrio  # noqa: F401
    _HAS_PYOGRIO = True
except Exception:
    _HAS_PYOGRIO = False

# Optional Azure blob access for data pockets
try:
    from .azure_config import (
        USE_AZURE_BLOB,
        AZURE_BLOB_BOUNDARIES,
        AZURE_BLOB_FACILITIES,
        AZURE_BLOB_POPULATION,
        AZURE_BLOB_REPORTING,
        AZURE_BLOB_OPTIMIZATION,
        AZURE_STORAGE_CONTAINER_ASSETS,
        read_blob_as_bytes,
        read_geojson_from_blob,
        read_csv_from_blob,
        list_blob_names,
        get_blob_url,
    )
except Exception:
    USE_AZURE_BLOB = False
    AZURE_BLOB_BOUNDARIES = "boundaries-data"
    AZURE_BLOB_FACILITIES = "facilities-data"
    AZURE_BLOB_POPULATION = "population-data"
    AZURE_BLOB_REPORTING = "reporting-data"
    AZURE_BLOB_OPTIMIZATION = "optimization"
    AZURE_STORAGE_CONTAINER_ASSETS = "assets"
    def get_blob_url(*args, **kwargs):
        raise FileNotFoundError("Azure blob access not configured")
    def read_blob_as_bytes(*args, **kwargs):
        raise FileNotFoundError("Azure blob access not configured")
    def read_geojson_from_blob(*args, **kwargs):
        raise FileNotFoundError("Azure blob access not configured")
    def read_csv_from_blob(*args, **kwargs):
        raise FileNotFoundError("Azure blob access not configured")
    def list_blob_names(*args, **kwargs):
        return []

# ============================================================================
# Constants
# ============================================================================
BOOTSTRAP_THEME = dbc.themes.BOOTSTRAP
WHITE_BG = "#FFFFFF"
INK = "#0a0a0a"
HEINEKEN_500 = "#008200"
HEINEKEN_400 = "#339b33"
HEINEKEN_700 = "#005c00"
RED_600 = "#DC2626"
MOSS_BG = WHITE_BG
GREEN_PRIMARY = HEINEKEN_500
GREEN_SECONDARY = HEINEKEN_400
OFF_WHITE = WHITE_BG
GREENS_GRADIENT_CSS = f"linear-gradient(to top, {GREEN_PRIMARY}, {GREEN_SECONDARY})"
GREEN_200 = "#BBF7D0"
DEFAULT_COUNTRY = os.getenv("DEFAULT_COUNTRY", "Timor-Leste")
_country_name = DEFAULT_COUNTRY
# Comma-separated list (e.g. "Timor-Leste,Eswatini") — limits dropdown, world stats, and map to these countries only
_VIZ_ALLOWED_RAW = os.getenv("VIZ_ALLOWED_COUNTRIES", "").strip()


def _viz_allowed_countries() -> frozenset[str] | None:
    if not _VIZ_ALLOWED_RAW:
        return None
    s = frozenset(c.strip() for c in _VIZ_ALLOWED_RAW.split(",") if c.strip())
    return s if s else None


def _filter_viz_allowed_countries(values: list[str]) -> list[str]:
    allowed = _viz_allowed_countries()
    if not allowed:
        return list(values)
    out = [c for c in values if c in allowed]
    if DEFAULT_COUNTRY in allowed and DEFAULT_COUNTRY not in out:
        out.insert(0, DEFAULT_COUNTRY)
    elif not out and DEFAULT_COUNTRY:
        out = [DEFAULT_COUNTRY]
    return out
# Skip heavy blob work at import on Azure so the container starts within timeout (exit 127 / timeout).
# When Azure is not configured, skip by default so local runs start quickly.
_SKIP_HEAVY_STARTUP = os.getenv("SKIP_HEAVY_STARTUP", "").lower() in ("1", "true", "yes") or not USE_AZURE_BLOB
# Paths relative to app directory so data is found regardless of cwd
_APP_DIR = Path(__file__).resolve().parent  # vizdash package directory
PROJECT_ROOT = _APP_DIR.parent  # repository root (viz-app-lean)
POCKETS_DIR = PROJECT_ROOT / "data_pockets"
POCKETS_PREFIX = f"{_country_name}/pockets"
SKIP_POP_ALL = os.getenv("SKIP_POP_ALL", "1") == "1"
_PROV_POP_CACHE = {}
_SUMMARY_POCKETS_CACHE = {}
_HOME_POCKETS_CACHE = {}
_PARETO_POCKET_CACHE = {}
_OPTIMIZATION_BLOB_CACHE = {}
_COUNTRY_DATA_CACHE = {}
# Precomputed global: one blob read for world stats + country list (avoids N blob calls)
_PRECOMPUTED_GLOBAL: dict | None = None
_PRECOMPUTED_GLOBAL_LOADED = False
_PRECOMPUTED_LAST_ERROR: str | None = None  # for diagnostics when precomputed load fails
# Cached world stats from data pockets (world_summary / province_summary / precomputed) for UI
_WORLD_STATS_CACHE: dict = {}  # {"access", "noaccess", "pct", "fac", "source"}
# Last run per-country debug (for /debug/stats root-cause analysis)
_LAST_WORLD_STATS_DEBUG: list = []  # [{"country", "source", "access", "noaccess", "error?"}, ...]
# Cache world map boundary per country so we don't re-read blob
_WORLD_MAP_BOUNDARY_CACHE: dict[str, gpd.GeoDataFrame | None] = {}
_pocket_cache_env = os.getenv("POCKET_CACHE_DIR", "data_cache/pockets").replace("\\", "/")
_POCKET_CACHE_DIR = Path(_pocket_cache_env) if Path(_pocket_cache_env).is_absolute() else PROJECT_ROOT / _pocket_cache_env
PREFER_AZURE_BLOB = os.getenv("PREFER_AZURE_BLOB", "1") == "1"
ADMIN1_SUFFIX = "geo_boundaries_admin.geojson"
POP_ACCESS_SUFFIX = "pop_with_access.geojson"
POP_NOACCESS_SUFFIX = "pop_without_access.geojson"
FACILITIES_SUFFIX = "current_hospitals.geojson"
PARETO_FILENAME = "facility_coverage_with_locations.csv"

if SKIP_POP_ALL:
    print("[BOOT] SKIP_POP_ALL=1: skipping full population GeoJSON loads.")

# ============================================================================
# Country Helpers
# ============================================================================
def _country_filename(country: str, suffix: str) -> str:
    return f"{country}_{suffix}"

def _pockets_prefix(country: str) -> str:
    return f"{country}/pockets"


# Blob path for precomputed world stats + country list (single read instead of N)
PRECOMPUTED_GLOBAL_BLOB = "viz_precomputed/global.json"


def _load_precomputed_global() -> dict | None:
    """Load viz_precomputed/global.json from blob once. Used for world stats and country list so we avoid N blob calls."""
    global _PRECOMPUTED_GLOBAL, _PRECOMPUTED_GLOBAL_LOADED, _PRECOMPUTED_LAST_ERROR
    if _PRECOMPUTED_GLOBAL_LOADED:
        return _PRECOMPUTED_GLOBAL
    _PRECOMPUTED_GLOBAL_LOADED = True
    _PRECOMPUTED_LAST_ERROR = None
    if not USE_AZURE_BLOB:
        _PRECOMPUTED_LAST_ERROR = "USE_AZURE_BLOB is False"
        return None
    try:
        raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, PRECOMPUTED_GLOBAL_BLOB, timeout=30)
        _PRECOMPUTED_GLOBAL = json.loads(raw.decode("utf-8"))
        return _PRECOMPUTED_GLOBAL
    except Exception as e:
        _PRECOMPUTED_LAST_ERROR = str(e)[:500]
        _PRECOMPUTED_GLOBAL = None
        return None


def _select_blob_for_country(container: str, country: str, preferred_suffixes: list[str]) -> str | None:
    """List blobs under container with prefix '{country}/' and return the first name matching any preferred suffix (case-insensitive).
    Ensures we pick the correct file regardless of exact naming in blob (e.g. Country_boundaries.geojson vs Country_geo_boundaries_admin.geojson)."""
    if not USE_AZURE_BLOB:
        return None
    try:
        names = list_blob_names(container, f"{country}/")
        if not names:
            return None
        suffixes_lower = [s.lower() for s in preferred_suffixes]
        for suf in suffixes_lower:
            for n in names:
                if n.lower().endswith(suf):
                    return n
        return min(names, key=lambda x: x.lower())
    except Exception:
        return None


def _load_world_map_boundary(country: str):
    """Lightweight load of admin1 boundary only from blob or local (for world map). Returns gdf with province column or None. Cached per country."""
    if country in _WORLD_MAP_BOUNDARY_CACHE:
        return _WORLD_MAP_BOUNDARY_CACHE[country]
    result = None
    # 1) Azure blob
    if USE_AZURE_BLOB:
        blob_name = _select_blob_for_country(
            AZURE_BLOB_BOUNDARIES,
            country,
            ["geo_boundaries_admin.geojson", "boundaries.geojson", "_boundaries.geojson"],
        )
        if blob_name:
            try:
                raw = read_blob_as_bytes(AZURE_BLOB_BOUNDARIES, blob_name, timeout=60)
                gdf = _gpd_read(BytesIO(raw))
                name_col = next(
                    (c for c in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"] if c in gdf.columns),
                    None,
                )
                if name_col is not None:
                    gdf = gdf.rename(columns={name_col: "province"}).drop_duplicates(subset="province").copy()
                    gdf["province"] = gdf["province"].astype(str).str.strip()
                    result = gdf
            except Exception:
                pass
    if result is None:
        # 2) Local: skip large outline files (>300KB) so world map stays responsive; use country markers instead
        _MAX_OUTLINE_BYTES = 300_000
        for base_dir in (POCKETS_DIR, _POCKET_CACHE_DIR):
            outline_path = base_dir / country / "home" / "world_outline.geojson"
            if outline_path.exists() and outline_path.stat().st_size <= _MAX_OUTLINE_BYTES:
                try:
                    gdf = _gpd_read(outline_path)
                    if gdf is not None and len(gdf) > 0 and hasattr(gdf, "geometry"):
                        name_col = next(
                            (c for c in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"] if c in gdf.columns),
                            None,
                        )
                        if name_col is not None:
                            gdf = gdf.rename(columns={name_col: "province"}).drop_duplicates(subset="province").copy()
                        else:
                            gdf = gdf.copy()
                            gdf["province"] = country
                        gdf["province"] = gdf["province"].astype(str).str.strip()
                        result = gdf
                        break
                except Exception:
                    pass
    _WORLD_MAP_BOUNDARY_CACHE[country] = result
    return result


# Approximate (lon, lat) centers for world map markers when boundary file is too large to load
COUNTRY_CENTERS = {
    "Albania": (20.0, 41.2),
    "Armenia": (45.0, 40.1),
    "Bangladesh": (90.4, 23.7),
    "Bhutan": (90.4, 27.4),
    "Comoros": (43.3, -11.6),
    "Cyprus": (33.0, 35.0),
    "Djibouti": (42.6, 11.6),
    "Estonia": (26.0, 59.0),
    "Eswatini": (31.5, -26.5),
    "Fiji": (178.0, -18.0),
    "Gabon": (11.6, -0.4),
    "Georgia": (43.5, 42.3),
    "Kenya": (37.9, -0.0),
    "Latvia": (25.0, 57.0),
    "Lesotho": (28.5, -29.5),
    "Lithuania": (24.0, 56.0),
    "Luxembourg": (6.1, 49.8),
    "Malta": (14.5, 35.9),
    "Mauritius": (57.5, -20.3),
    "Montenegro": (19.2, 42.8),
    "Nepal": (84.1, 28.4),
    "Nigeria": (8.0, 9.1),
    "Philippines": (121.8, 12.9),
    "Rwanda": (29.9, -2.0),
    "Serbia": (21.0, 44.0),
    "Slovenia": (14.8, 46.1),
    "Suriname": (-56.0, 4.0),
    "Timor-Leste": (125.5, -8.8),
    "Vietnam": (108.3, 14.1),
    "Zambia": (28.3, -15.4),
}


_COUNTRY_OPTIONS_CACHE = {"ts": 0.0, "values": [DEFAULT_COUNTRY]}

def list_available_countries(refresh_seconds: int = 300) -> list[str]:
    now = time.time()
    cached = _COUNTRY_OPTIONS_CACHE.get("values") or []
    if cached and (now - _COUNTRY_OPTIONS_CACHE.get("ts", 0.0) < refresh_seconds):
        return cached
    # Precomputed global: one blob read gives country list (no list_blob_names)
    precomp = _load_precomputed_global()
    if isinstance(precomp, dict) and "countries" in precomp:
        values = list(precomp["countries"])
        if values:
            values = _filter_viz_allowed_countries(values)
            if DEFAULT_COUNTRY not in values:
                values.insert(0, DEFAULT_COUNTRY)
            _COUNTRY_OPTIONS_CACHE["ts"] = now
            _COUNTRY_OPTIONS_CACHE["values"] = values
            return values
    if not USE_AZURE_BLOB:
        # Discover countries from local data_pockets / data_cache
        values_set = set()
        for base_dir in (POCKETS_DIR, _POCKET_CACHE_DIR):
            if not base_dir.exists():
                continue
            for p in base_dir.iterdir():
                if p.is_dir() and not p.name.startswith("."):
                    summary_f = p / "home" / "world_summary.json"
                    outline_f = p / "home" / "world_outline.geojson"
                    if summary_f.exists() or outline_f.exists():
                        values_set.add(p.name)
        values = sorted(values_set) if values_set else [DEFAULT_COUNTRY]
        values = _filter_viz_allowed_countries(values)
    else:
        # Prefer boundaries so world map shows all countries that have boundary files
        values_set = set()
        try:
            boundary_names = list_blob_names(AZURE_BLOB_BOUNDARIES, "")
            for n in boundary_names:
                if "/" in n:
                    values_set.add(n.split("/", 1)[0])
        except Exception:
            pass
        # Also include countries from population-data (pockets, etc.); exclude viz_precomputed
        try:
            pop_names = list_blob_names(AZURE_BLOB_POPULATION, "")
            for n in pop_names:
                if "/" in n:
                    top = n.split("/", 1)[0]
                    if top.lower() != "viz_precomputed":
                        values_set.add(top)
        except Exception:
            pass
        # Include countries from facilities so dropdown has all available
        try:
            for n in list_blob_names(AZURE_BLOB_FACILITIES, ""):
                if "/" in n:
                    values_set.add(n.split("/", 1)[0])
        except Exception:
            pass
        values = sorted(values_set)
        if not values:
            values = [DEFAULT_COUNTRY]
        values = _filter_viz_allowed_countries(values)
    if DEFAULT_COUNTRY not in values:
        values.insert(0, DEFAULT_COUNTRY)
    _COUNTRY_OPTIONS_CACHE["ts"] = now
    _COUNTRY_OPTIONS_CACHE["values"] = values
    return values

if _SKIP_HEAVY_STARTUP:
    COUNTRY_OPTIONS = [_country_name]
    _all_countries_for_world = []
else:
    try:
        COUNTRY_OPTIONS = list_available_countries()
        _all_countries_for_world = list_available_countries(refresh_seconds=0)
    except Exception as e:
        print(f"Warning: Could not load country list (using default): {e}")
        COUNTRY_OPTIONS = [_country_name]
        _all_countries_for_world = []


def _get_summary_value(s: dict, *key_candidates: str) -> float:
    """Get first non-None value from dict for any of the key candidates; also try case-insensitive match."""
    for k in key_candidates:
        if k in s and s[k] is not None:
            try:
                return float(s[k])
            except (TypeError, ValueError):
                pass
    low = {str(k).lower().replace(" ", "_"): k for k in s if isinstance(k, str)}
    for cand in key_candidates:
        c = cand.lower().replace(" ", "_")
        if c in low and s.get(low[c]) is not None:
            try:
                return float(s[low[c]])
            except (TypeError, ValueError):
                pass
    return 0.0


def _summary_values(s: dict) -> tuple[float, float, int]:
    """Extract (pop_with_access, pop_without_access, facility_count) from a summary dict. Supports alternate key names and case."""
    access = _get_summary_value(
        s, "pop_with_access", "population_with_access", "pop_with_access_30min", "population_with_access_30min"
    )
    noaccess = _get_summary_value(
        s, "pop_without_access", "population_without_access", "pop_without_access_30min", "population_without_access_30min"
    )
    fac = int(_get_summary_value(s, "facility_count", "facility_count_total") or 0)
    return access, noaccess, fac


def _compute_world_stats():
    """Aggregate from data pockets (precomputed or world_summary/province_summary). Fills _WORLD_STATS_CACHE for UI."""
    global _WORLD_STATS_CACHE, _LAST_WORLD_STATS_DEBUG
    _LAST_WORLD_STATS_DEBUG = []
    precomp = _load_precomputed_global()
    total_access = total_noaccess = 0.0
    total_fac = 0
    allowed = _viz_allowed_countries()
    if isinstance(precomp, dict) and "world_summaries" in precomp:
        for c, s in (precomp.get("world_summaries") or {}).items():
            if allowed is not None and c not in allowed:
                continue
            if isinstance(s, dict):
                a, n, f = _summary_values(s)
                total_access += a
                total_noaccess += n
                total_fac += f
        total = total_access + total_noaccess
        if total > 0:
            access_pct = (100.0 * total_access / total) if total > 0 else 0.0
            _WORLD_STATS_CACHE = {"access": total_access, "noaccess": total_noaccess, "pct": access_pct, "fac": total_fac, "source": "precomputed"}
            return total_access, total_noaccess, access_pct, total_fac
        # Precomputed has facilities but zero population (common when global.json was built before pop data). Fill population from per-country pockets.
        countries_for_aggregate = _filter_viz_allowed_countries(list(precomp.get("countries") or [])) or list_available_countries(refresh_seconds=0)
        use_precomputed_fac_only = True  # keep total_fac from precomputed; only add access/noaccess from pockets
    else:
        countries_for_aggregate = _all_countries_for_world if _all_countries_for_world else list_available_countries(refresh_seconds=0)
        use_precomputed_fac_only = False
    total_access = total_noaccess = 0.0
    if not use_precomputed_fac_only:
        total_fac = 0
    max_debug = 20
    for c in countries_for_aggregate:
        # Prefer world_summary; if it has zero population, fall through to province_summary (same as build_precomputed_global)
        used = False
        try:
            summary = _load_world_summary_only(c)
            if summary and isinstance(summary, dict):
                a, n, f = _summary_values(summary)
                if (a + n) > 0:
                    total_access += a
                    total_noaccess += n
                    if not use_precomputed_fac_only:
                        total_fac += f
                    used = True
                    if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                        _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "world_summary_only", "access": a, "noaccess": n, "raw_keys": list(summary.keys())[:15]})
                # else: world_summary has 0 population - try province_summary below
        except Exception as e:
            if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "world_summary_only", "error": str(e)[:200]})
        if used:
            continue
        try:
            ps = _load_province_summary_only(c)
            if ps is not None and len(ps) > 0:
                a = float(pd.to_numeric(ps.get("pop_with_access", pd.Series([0])), errors="coerce").sum())
                n = float(pd.to_numeric(ps.get("pop_without_access", pd.Series([0])), errors="coerce").sum())
                if (a + n) > 0:
                    total_access += a
                    total_noaccess += n
                    if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                        _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "province_summary_only", "access": a, "noaccess": n})
                    continue
        except Exception as e:
            if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "province_summary_only", "error": str(e)[:200]})
        try:
            pmt_a, pmt_n = _load_pmts_30min_pop_totals(c)
            if (pmt_a + pmt_n) > 0:
                total_access += pmt_a
                total_noaccess += pmt_n
                if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                    _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "pmts_30min_driving", "access": pmt_a, "noaccess": pmt_n})
                continue
        except Exception as e:
            if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "pmts_30min_driving", "error": str(e)[:200]})
        try:
            bundle = _load_summary_pockets(c)
            if isinstance(bundle, dict) and bundle.get("province_summary") is not None:
                ps = bundle["province_summary"]
                if len(ps) > 0:
                    acc_col = next((col for col in ps.columns if str(col).lower().replace(" ", "_") == "pop_with_access"), "pop_with_access")
                    noacc_col = next((col for col in ps.columns if str(col).lower().replace(" ", "_") == "pop_without_access"), "pop_without_access")
                    fac_col = next((col for col in ps.columns if str(col).lower().replace(" ", "_") == "facility_count"), "facility_count")
                    a = float(pd.to_numeric(ps.get(acc_col, pd.Series([0])), errors="coerce").sum())
                    n = float(pd.to_numeric(ps.get(noacc_col, pd.Series([0])), errors="coerce").sum())
                    if (a + n) > 0:
                        total_access += a
                        total_noaccess += n
                        if not use_precomputed_fac_only:
                            total_fac += int(pd.to_numeric(ps.get(fac_col, pd.Series([0])), errors="coerce").sum())
                        if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                            _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "summary_pockets", "access": a, "noaccess": n, "cols": list(ps.columns)[:12]})
                        continue
                    if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                        _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "summary_pockets", "access": a, "noaccess": n, "note": "zero_pop_skip"})
        except Exception as e:
            if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "summary_pockets", "error": str(e)[:200]})
        try:
            hp = _load_home_pockets(c)
            if hp and isinstance(hp, dict):
                s = hp.get("summary") or {}
                a, n, f = _summary_values(s)
                if (a + n) > 0:
                    total_access += a
                    total_noaccess += n
                    if not use_precomputed_fac_only:
                        total_fac += f
                    if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                        _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "home_pockets", "access": a, "noaccess": n})
                elif len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                    _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "home_pockets", "access": a, "noaccess": n, "note": "zero_pop_outline_only"})
        except Exception as e:
            if len(_LAST_WORLD_STATS_DEBUG) < max_debug:
                _LAST_WORLD_STATS_DEBUG.append({"country": c, "source": "home_pockets", "error": str(e)[:200]})
    total = total_access + total_noaccess
    access_pct = (100.0 * total_access / total) if total > 0 else 0.0
    source = "precomputed+data_pockets" if use_precomputed_fac_only else "data_pockets"
    _WORLD_STATS_CACHE = {"access": total_access, "noaccess": total_noaccess, "pct": access_pct, "fac": total_fac, "source": source}
    return total_access, total_noaccess, access_pct, total_fac


def get_cached_world_stats(refresh: bool = False):
    """Return world stats for UI from cache (data pockets). Compute once and cache."""
    global _WORLD_STATS_CACHE
    if not refresh and _WORLD_STATS_CACHE and isinstance(_WORLD_STATS_CACHE.get("fac"), (int, float)):
        return _WORLD_STATS_CACHE
    acc, noacc, pct, fac = _compute_world_stats()
    return _WORLD_STATS_CACHE


# World-level stats for home page initial render (skip heavy blob at startup on Azure to avoid timeout)
if _SKIP_HEAVY_STARTUP:
    _world_nat_access, _world_nat_noaccess, _world_tl_access_pct, _world_nat_fac = 0.0, 0.0, 0.0, 0
else:
    try:
        _world_nat_access, _world_nat_noaccess, _world_tl_access_pct, _world_nat_fac = _compute_world_stats()
    except Exception:
        _world_nat_access, _world_nat_noaccess, _world_tl_access_pct, _world_nat_fac = 0.0, 0.0, 0.0, 0

# ============================================================================
# Data Loading - Notebook-aligned (local files)
# ============================================================================
ADMIN1_PATH = _country_filename(_country_name, ADMIN1_SUFFIX)
POP_ACCESS_PATH = _country_filename(_country_name, POP_ACCESS_SUFFIX)
POP_NOACCESS_PATH = _country_filename(_country_name, POP_NOACCESS_SUFFIX)
FACILITIES_PATH = _country_filename(_country_name, FACILITIES_SUFFIX)
PARETO_PATH = PARETO_FILENAME
CRS_WGS84 = "EPSG:4326"
APP_BUILD_ID = "debug-province-14"


def _drop_sjoin_index_cols(*dfs):
    for df in dfs:
        if isinstance(df, (pd.DataFrame, gpd.GeoDataFrame)) and len(df):
            df.drop(columns=["index_left", "index_right"], inplace=True, errors="ignore")

def _normalize_province_key(value: str | None) -> str:
    if value is None:
        return ""
    key = str(value).strip()
    if "::" in key:
        key = key.split("::", 1)[1].strip()
    return key

def _gpd_read(path_or_bytes):
    if _HAS_PYOGRIO:
        return gpd.read_file(path_or_bytes, engine="pyogrio").to_crs(CRS_WGS84)
    return gpd.read_file(path_or_bytes).to_crs(CRS_WGS84)


def _read_geojson_local_or_blob(filename: str, container: str, country: str | None = None) -> gpd.GeoDataFrame:
    country = country or _country_name
    local_path = Path(filename)
    blob_name = f"{country}/{filename}"
    if USE_AZURE_BLOB and PREFER_AZURE_BLOB:
        try:
            raw = read_blob_as_bytes(container, blob_name)
            return _gpd_read(BytesIO(raw))
        except Exception:
            try:
                raw = read_blob_as_bytes(container, filename)
                return _gpd_read(BytesIO(raw))
            except Exception:
                pass
    if local_path.exists():
        return _gpd_read(local_path)
    if USE_AZURE_BLOB:
        try:
            raw = read_blob_as_bytes(container, blob_name)
            return _gpd_read(BytesIO(raw))
        except Exception:
            raw = read_blob_as_bytes(container, filename)
            return _gpd_read(BytesIO(raw))
    raise FileNotFoundError(f"Missing {local_path} and blob not available: {blob_name}")

def _load_province_pop_pocket(province: str, country: str | None = None) -> pd.DataFrame | None:
    key = _normalize_province_key(province)
    country = country or _country_name
    if not key or key.lower() == "all":
        return None
    cache_key = (country, key)
    if cache_key in _PROV_POP_CACHE:
        return _PROV_POP_CACHE[cache_key]
    local_path = POCKETS_DIR / country / "province_pop" / f"{key}.csv"
    legacy_local_path = POCKETS_DIR / "province_pop" / f"{key}.csv"
    cache_path = _POCKET_CACHE_DIR / country / "province_pop" / f"{key}.csv"
    df = None
    if USE_AZURE_BLOB and PREFER_AZURE_BLOB:
        blob_name = f"{_pockets_prefix(country)}/province_pop/{key}.csv"
        try:
            raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, blob_name)
            df = pd.read_csv(BytesIO(raw))
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_bytes(raw)
            except Exception:
                pass
        except Exception:
            df = None
    if df is None and local_path.exists():
        try:
            df = pd.read_csv(local_path)
        except Exception:
            df = None
    if df is None and legacy_local_path.exists():
        try:
            df = pd.read_csv(legacy_local_path)
        except Exception:
            df = None
    if df is None and legacy_local_path.exists():
        try:
            df = pd.read_csv(legacy_local_path)
        except Exception:
            df = None
    if df is None and cache_path.exists():
        try:
            df = pd.read_csv(cache_path)
        except Exception:
            df = None
    if df is None and USE_AZURE_BLOB:
        blob_name = f"{_pockets_prefix(country)}/province_pop/{key}.csv"
        try:
            raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, blob_name)
            df = pd.read_csv(BytesIO(raw))
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_bytes(raw)
            except Exception:
                pass
        except Exception:
            df = None
    if df is None or len(df) == 0:
        return None
    # Normalize expected columns
    if "has_access" in df.columns:
        df["has_access"] = df["has_access"].astype(str).str.lower().isin(["true", "1", "yes"])
        df["color"] = df["has_access"].apply(lambda v: [0, 200, 0] if bool(v) else [255, 0, 0])
    for col in ("lon", "lat"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df.dropna(subset=[c for c in ("lon", "lat") if c in df.columns], inplace=True)
    _PROV_POP_CACHE[cache_key] = df
    return df


def _load_pareto_pocket(province: str, country: str | None = None) -> pd.DataFrame | None:
    key = _normalize_province_key(province)
    country = country or _country_name
    if not key or key.lower() == "all":
        return None
    cache_key = (country, key)
    if cache_key in _PARETO_POCKET_CACHE:
        return _PARETO_POCKET_CACHE[cache_key]
    local_path = POCKETS_DIR / country / "pareto" / f"{key}.csv"
    legacy_local_path = POCKETS_DIR / "pareto" / f"{key}.csv"
    cache_path = _POCKET_CACHE_DIR / country / "pareto" / f"{key}.csv"
    df = None

    def _normalize_pareto_df(tmp, profile=None, range_type=None, range_value=None):
        tmp = tmp.copy()
        if profile and "profile" not in tmp.columns:
            tmp["profile"] = profile
        if range_type and "range_type" not in tmp.columns:
            tmp["range_type"] = range_type
        if range_value is not None and "range_value" not in tmp.columns:
            tmp["range_value"] = range_value
        if "province" not in tmp.columns:
            tmp["province"] = tmp["admin_area"] if "admin_area" in tmp.columns else key
        # Map common CSV column names to expected names for Pareto callback
        for old, new in [("n_facilities", "num_facilities"), ("facility_count", "num_facilities"),
                         ("coverage", "coverage_pct"), ("access_pct", "coverage_pct"), ("access_%", "coverage_pct"),
                         ("population_with_access_pct", "coverage_pct")]:
            if old in tmp.columns and new not in tmp.columns:
                tmp[new] = pd.to_numeric(tmp[old], errors="coerce")
        return tmp

    # 1) Try population-data pocket first (most countries have pareto here when built)
    if USE_AZURE_BLOB and PREFER_AZURE_BLOB:
        try:
            blob_name = f"{_pockets_prefix(country)}/pareto/{key}.csv"
            raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, blob_name)
            df = pd.read_csv(BytesIO(raw))
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_bytes(raw)
            except Exception:
                pass
        except Exception:
            pass

    # 2) Try reporting-data (per admin area: country/Province/..._facility_coverage.csv)
    if df is None and USE_AZURE_BLOB:
        try:
            prefix = f"{country}/{key}/"
            names = list_blob_names(AZURE_BLOB_REPORTING, prefix)
            frames = []
            for name in names:
                fname = name.rsplit("/", 1)[-1]
                if not (fname.endswith("_facility_coverage.csv") or fname.endswith("_optimum_facilities.csv")):
                    continue
                raw = read_blob_as_bytes(AZURE_BLOB_REPORTING, name)
                tmp = pd.read_csv(BytesIO(raw))
                parts = fname.rsplit("_", 3)
                profile = range_type = range_value = None
                if len(parts) == 4:
                    profile, range_type, range_value = parts[0], parts[1], parts[2]
                tmp = _normalize_pareto_df(tmp, profile, range_type, range_value)
                frames.append(tmp)
            if frames:
                df = pd.concat(frames, ignore_index=True)
        except Exception:
            pass

    # 3) Fallback: country-level facility_coverage CSV in reporting-data, filter by province
    if df is None and USE_AZURE_BLOB:
        try:
            prefix = f"{country}/"
            names = list_blob_names(AZURE_BLOB_REPORTING, prefix)
            for name in names:
                fname = name.rsplit("/", 1)[-1].lower()
                if ("facility_coverage" not in fname and "coverage_with_locations" not in fname) or not fname.endswith(".csv"):
                    continue
                raw = read_blob_as_bytes(AZURE_BLOB_REPORTING, name)
                tmp = pd.read_csv(BytesIO(raw))
                prov_col = next((c for c in ["admin_area", "province", "ADM1_EN", "name_1"] if c in tmp.columns), None)
                if prov_col:
                    tmp = tmp[tmp[prov_col].astype(str).str.strip().str.lower() == key.lower()]
                if len(tmp) > 0:
                    if "province" not in tmp.columns and prov_col:
                        tmp = tmp.copy()
                        tmp["province"] = tmp[prov_col]
                    df = tmp
                    break
        except Exception:
            pass

    if df is None and local_path.exists():
        try:
            df = pd.read_csv(local_path)
        except Exception:
            df = None
    if df is None and legacy_local_path.exists():
        try:
            df = pd.read_csv(legacy_local_path)
        except Exception:
            df = None
    if df is None and cache_path.exists():
        try:
            df = pd.read_csv(cache_path)
        except Exception:
            df = None

    # Fallback: build synthetic pareto from province_mode_threshold_stats so every country/province can show a curve
    if (df is None or len(df) == 0) and USE_AZURE_BLOB and key:
        try:
            pmts = read_csv_from_blob(
                AZURE_BLOB_POPULATION,
                f"{_pockets_prefix(country)}/summary/province_mode_threshold_stats.csv",
            )
        except Exception:
            pmts = pd.DataFrame()
        if isinstance(pmts, pd.DataFrame) and len(pmts) > 0 and "province" in pmts.columns:
            need = {"profile", "range_type", "range_value", "facility_count", "access_pct"}
            if need.issubset(set(pmts.columns)):
                sub = pmts[pmts["province"].astype(str).str.strip() == key].copy()
                if not sub.empty:
                    rows = []
                    for _, r in sub.iterrows():
                        nf = int(pd.to_numeric(r.get("facility_count", 0), errors="coerce") or 0)
                        pct = float(pd.to_numeric(r.get("access_pct", 0), errors="coerce") or 0)
                        rtyp = str(r.get("range_type", "")).strip().lower()
                        rval = float(pd.to_numeric(r.get("range_value", 0), errors="coerce") or 0)
                        prof = str(r.get("profile", "driving")).strip().lower()
                        rows.append({"province": key, "profile": prof, "range_type": rtyp, "range_value": rval, "num_facilities": 0, "coverage_pct": 0.0, "hosp_ids": [], "locations": [], "country": country})
                        rows.append({"province": key, "profile": prof, "range_type": rtyp, "range_value": rval, "num_facilities": nf, "coverage_pct": pct, "hosp_ids": [], "locations": [], "country": country})
                    df = pd.DataFrame(rows)

    if df is None or len(df) == 0:
        return None
    df = _normalize_pareto_df(df)
    if "locations" in df.columns:
        def _parse_locations(value):
            if value is None or (isinstance(value, float) and np.isnan(value)):
                return []
            if isinstance(value, (list, tuple)):
                return list(value)
            text = str(value).strip()
            if not text or text == "[]":
                return []
            try:
                parsed = ast.literal_eval(text)
                if isinstance(parsed, (list, tuple)):
                    return list(parsed)
            except Exception:
                return []
            return []
        df = df.copy()
        df["locations"] = df["locations"].apply(_parse_locations)
    _PARETO_POCKET_CACHE[cache_key] = df
    return df


def _optimization_prefix(province: str, mode: str, time_sec: int | None, dist_km: int | None, country: str | None = None) -> str | None:
    if not province:
        return None
    country = country or _country_name
    profile = "driving-car" if str(mode).lower() != "walking" else "foot-walking"
    if str(mode).lower() == "walking":
        if time_sec is None:
            return None
        range_type = "time"
        range_value = str(int(time_sec))
    else:
        if dist_km is not None:
            range_type = "distance"
            range_value = f"{float(dist_km):.1f}"
        elif time_sec is not None:
            range_type = "time"
            range_value = str(int(time_sec))
        else:
            return None
    return f"{country}/{province}/{profile}/{range_type}/{range_value}/"


def _load_latest_optimization_points(
    province: str, mode: str, time_sec: int | None, dist_km: int | None, country: str | None = None
) -> list[tuple[float, float]]:
    key = _normalize_province_key(province)
    country = country or _country_name
    if not key or not USE_AZURE_BLOB:
        return []
    prefix = _optimization_prefix(key, mode, time_sec, dist_km, country=country)
    if not prefix:
        return []
    cache_key = (country, key, mode, time_sec, dist_km)
    if cache_key in _OPTIMIZATION_BLOB_CACHE:
        return _OPTIMIZATION_BLOB_CACHE[cache_key]

    names = list_blob_names(AZURE_BLOB_OPTIMIZATION, prefix)
    best = None
    best_iter = -1
    for name in names:
        fname = name.rsplit("/", 1)[-1]
        if not fname.endswith("_new_suggested_hospitals.geojson"):
            continue
        base = fname.split("_", 1)[0]
        it = -1
        if base.isdigit():
            it = int(base)
        elif base.startswith("pareto-"):
            try:
                it = int(base.split("-", 1)[1])
            except Exception:
                it = -1
        if it > best_iter:
            best_iter = it
            best = name
    if not best:
        _OPTIMIZATION_BLOB_CACHE[cache_key] = []
        return []

    try:
        raw = read_blob_as_bytes(AZURE_BLOB_OPTIMIZATION, best)
        doc = json.loads(raw.decode("utf-8"))
        points = []
        seen = set()
        for feat in doc.get("features", []):
            props = feat.get("properties", {}) or {}
            lon = props.get("hosp_long")
            lat = props.get("hosp_lat")
            if lon is None or lat is None:
                geom = feat.get("geometry", {}) or {}
                coords = geom.get("coordinates")
                if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                    lon, lat = coords[0], coords[1]
            try:
                lon_f = float(lon)
                lat_f = float(lat)
            except Exception:
                continue
            key_pt = (round(lon_f, 6), round(lat_f, 6))
            if key_pt in seen:
                continue
            seen.add(key_pt)
            points.append((lon_f, lat_f))
        _OPTIMIZATION_BLOB_CACHE[cache_key] = points
        return points
    except Exception:
        _OPTIMIZATION_BLOB_CACHE[cache_key] = []
        return []


def _load_summary_pockets(country: str | None = None):
    global _SUMMARY_POCKETS_CACHE
    country = country or _country_name
    if isinstance(_SUMMARY_POCKETS_CACHE, dict) and country in _SUMMARY_POCKETS_CACHE:
        return _SUMMARY_POCKETS_CACHE[country]
    summary_dir = POCKETS_DIR / country / "summary"
    legacy_summary_dir = POCKETS_DIR / "summary"
    cache_dir = _POCKET_CACHE_DIR / country / "summary"
    province_summary_path = summary_dir / "province_summary.csv"
    choropleth_path = summary_dir / "choropleth_gdf.geojson"
    pmts_path = summary_dir / "province_mode_threshold_stats.csv"
    legacy_province_summary_path = legacy_summary_dir / "province_summary.csv"
    legacy_choropleth_path = legacy_summary_dir / "choropleth_gdf.geojson"
    legacy_pmts_path = legacy_summary_dir / "province_mode_threshold_stats.csv"
    province_summary_cache = cache_dir / "province_summary.csv"
    choropleth_cache = cache_dir / "choropleth_gdf.geojson"
    pmts_cache = cache_dir / "province_mode_threshold_stats.csv"

    province_summary = None
    choropleth_gdf = None
    province_mode_threshold_stats = None

    def _normalize_province_summary_columns(df):
        """Map common column name variants to standard names so _normalize_province_summary can run."""
        if df is None or len(df) == 0:
            return df
        df = df.copy()
        col_lower = {str(c).lower().replace(" ", "_").replace("-", "_"): c for c in df.columns}
        renames = {}
        if "province" not in df.columns:
            for alt in ("prov_name", "name_1", "adm1_en", "admin1", "region"):
                if alt in col_lower:
                    renames[col_lower[alt]] = "province"
                    break
        for std, alts in (
            ("pop_with_access", ("population_with_access", "pop_with_access_30min", "access", "with_access")),
            ("pop_without_access", ("population_without_access", "pop_without_access_30min", "no_access", "without_access")),
            ("facility_count", ("facility_count_total", "facilities", "fac_count")),
        ):
            if std not in df.columns and std not in renames.values():
                for a in alts:
                    if a in col_lower:
                        renames[col_lower[a]] = std
                        break
        if renames:
            df = df.rename(columns=renames)
        return df

    def _normalize_province_summary(df):
        if df is None or len(df) == 0:
            return None
        df = _normalize_province_summary_columns(df)
        if "province" not in df.columns:
            return None
        df = df.copy()
        df["province"] = df["province"].astype(str).str.strip()
        if "pop_with_access" in df.columns and "pop_without_access" in df.columns:
            df["pop_with_access"] = pd.to_numeric(df["pop_with_access"], errors="coerce").fillna(0.0)
            df["pop_without_access"] = pd.to_numeric(df["pop_without_access"], errors="coerce").fillna(0.0)
            # Blob/build pocket data is in raw population counts; do not scale
            total_sum = float(df["pop_with_access"].sum() + df["pop_without_access"].sum())
            max_val = float(max(df["pop_with_access"].max(), df["pop_without_access"].max()))
            # Only scale if values look like fractions (e.g. 0.5 = 500k) - avoid scaling raw counts
            if total_sum > 0 and total_sum < 1 and max_val < 1:
                df["pop_with_access"] = df["pop_with_access"] * 1_000_000
                df["pop_without_access"] = df["pop_without_access"] * 1_000_000
            if "total" not in df.columns:
                df["total"] = df["pop_with_access"] + df["pop_without_access"]
            if "access_pct" not in df.columns:
                df["access_pct"] = np.where(df["total"] > 0, 100.0 * df["pop_with_access"] / df["total"], 0.0)
            if "no_access_pct" not in df.columns:
                df["no_access_pct"] = 100.0 - df["access_pct"]
        return df

    def _normalize_choropleth(gdf, summary_df):
        if gdf is None or len(gdf) == 0:
            return None
        gdf = gdf.copy()
        if "province" not in gdf.columns:
            name_col = next(
                (c for c in ["NAME_1", "name_1", "prov_name", "ADM1_EN", "adm1_en"] if c in gdf.columns),
                None,
            )
            if name_col:
                gdf["province"] = gdf[name_col]
        if "province" in gdf.columns:
            gdf["province"] = gdf["province"].astype(str).str.strip()
        if summary_df is not None and "province" in gdf.columns:
            needed = {"pop_with_access", "pop_without_access", "total", "access_pct", "facility_count"}
            if not needed.issubset(set(gdf.columns)):
                gdf = gdf.merge(summary_df, on="province", how="left")
        return gdf

    if USE_AZURE_BLOB and PREFER_AZURE_BLOB:
        try:
            province_summary = _normalize_province_summary(
                read_csv_from_blob(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_summary.csv")
            )
            ch_raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/choropleth_gdf.geojson")
            choropleth_gdf = _gpd_read(BytesIO(ch_raw))
            province_mode_threshold_stats = read_csv_from_blob(
                AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_mode_threshold_stats.csv"
            )
            # Blob province_mode_threshold_stats uses raw population counts; avoid scaling
            if province_mode_threshold_stats is not None and len(province_mode_threshold_stats):
                pmts_total = float(
                    pd.to_numeric(province_mode_threshold_stats.get("pop_with_access", pd.Series([0])), errors="coerce").sum()
                    + pd.to_numeric(province_mode_threshold_stats.get("pop_without_access", pd.Series([0])), errors="coerce").sum()
                )
                pmts_max = float(max(
                    pd.to_numeric(province_mode_threshold_stats.get("pop_with_access", pd.Series([0])), errors="coerce").max(),
                    pd.to_numeric(province_mode_threshold_stats.get("pop_without_access", pd.Series([0])), errors="coerce").max(),
                ))
                # Only scale if clearly in millions (fractions)
                if pmts_total > 0 and pmts_total < 1 and pmts_max < 1:
                    province_mode_threshold_stats = province_mode_threshold_stats.copy()
                    province_mode_threshold_stats["pop_with_access"] = pd.to_numeric(
                        province_mode_threshold_stats.get("pop_with_access", 0), errors="coerce"
                    ).fillna(0) * 1_000_000
                    province_mode_threshold_stats["pop_without_access"] = pd.to_numeric(
                        province_mode_threshold_stats.get("pop_without_access", 0), errors="coerce"
                    ).fillna(0) * 1_000_000
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                if province_summary is not None:
                    province_summary.to_csv(province_summary_cache, index=False)
                if choropleth_gdf is not None:
                    choropleth_gdf.to_file(choropleth_cache, driver="GeoJSON")
                if province_mode_threshold_stats is not None:
                    province_mode_threshold_stats.to_csv(pmts_cache, index=False)
            except Exception:
                pass
        except Exception:
            province_summary = None
    if province_summary is None and province_summary_path.exists() and choropleth_path.exists() and pmts_path.exists():
        try:
            province_summary = _normalize_province_summary(pd.read_csv(province_summary_path))
            choropleth_gdf = _gpd_read(choropleth_path)
            province_mode_threshold_stats = pd.read_csv(pmts_path)
        except Exception:
            province_summary = None
    if province_summary is None and legacy_province_summary_path.exists() and legacy_choropleth_path.exists() and legacy_pmts_path.exists():
        try:
            province_summary = _normalize_province_summary(pd.read_csv(legacy_province_summary_path))
            choropleth_gdf = _gpd_read(legacy_choropleth_path)
            province_mode_threshold_stats = pd.read_csv(legacy_pmts_path)
        except Exception:
            province_summary = None
    elif province_summary is None and province_summary_cache.exists() and choropleth_cache.exists() and pmts_cache.exists():
        try:
            province_summary = _normalize_province_summary(pd.read_csv(province_summary_cache))
            choropleth_gdf = _gpd_read(choropleth_cache)
            province_mode_threshold_stats = pd.read_csv(pmts_cache)
        except Exception:
            province_summary = None
    elif province_summary is None and USE_AZURE_BLOB:
        try:
            province_summary = _normalize_province_summary(
                read_csv_from_blob(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_summary.csv")
            )
            ch_raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/choropleth_gdf.geojson")
            choropleth_gdf = _gpd_read(BytesIO(ch_raw))
            province_mode_threshold_stats = read_csv_from_blob(
                AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/summary/province_mode_threshold_stats.csv"
            )
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                if province_summary is not None:
                    province_summary.to_csv(province_summary_cache, index=False)
                if choropleth_gdf is not None:
                    choropleth_gdf.to_file(choropleth_cache, driver="GeoJSON")
                if province_mode_threshold_stats is not None:
                    province_mode_threshold_stats.to_csv(pmts_cache, index=False)
            except Exception:
                pass
        except Exception:
            province_summary = None

    if choropleth_gdf is not None:
        choropleth_gdf = _normalize_choropleth(choropleth_gdf, province_summary)

    if province_summary is None or choropleth_gdf is None or province_mode_threshold_stats is None:
        _SUMMARY_POCKETS_CACHE = None
        return None

    _SUMMARY_POCKETS_CACHE[country] = {
        "province_summary": province_summary,
        "choropleth_gdf": choropleth_gdf,
        "province_mode_threshold_stats": province_mode_threshold_stats,
    }
    return _SUMMARY_POCKETS_CACHE[country]


def _load_home_pockets(country: str | None = None):
    global _HOME_POCKETS_CACHE
    country = country or _country_name
    if isinstance(_HOME_POCKETS_CACHE, dict) and country in _HOME_POCKETS_CACHE:
        return _HOME_POCKETS_CACHE[country]
    home_dir = POCKETS_DIR / country / "home"
    legacy_home_dir = POCKETS_DIR / "home"
    cache_dir = _POCKET_CACHE_DIR / country / "home"
    summary_path = home_dir / "world_summary.json"
    outline_path = home_dir / "world_outline.geojson"
    legacy_summary_path = legacy_home_dir / "world_summary.json"
    legacy_outline_path = legacy_home_dir / "world_outline.geojson"
    summary_cache = cache_dir / "world_summary.json"
    outline_cache = cache_dir / "world_outline.geojson"

    summary = None
    outline_gdf = None
    if USE_AZURE_BLOB and PREFER_AZURE_BLOB:
        try:
            summary_raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/home/world_summary.json")
            outline_raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/home/world_outline.geojson")
            summary = json.loads(summary_raw.decode("utf-8"))
            outline_gdf = _gpd_read(BytesIO(outline_raw))
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                summary_cache.write_text(json.dumps(summary), encoding="utf-8")
                outline_cache.write_bytes(outline_raw)
            except Exception:
                pass
        except Exception:
            summary = None
    if summary is None and summary_path.exists() and outline_path.exists():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            outline_gdf = _gpd_read(outline_path)
        except Exception:
            summary = None
    if summary is None and legacy_summary_path.exists() and legacy_outline_path.exists():
        try:
            summary = json.loads(legacy_summary_path.read_text(encoding="utf-8"))
            outline_gdf = _gpd_read(legacy_outline_path)
        except Exception:
            summary = None
    elif summary is None and summary_cache.exists() and outline_cache.exists():
        try:
            summary = json.loads(summary_cache.read_text(encoding="utf-8"))
            outline_gdf = _gpd_read(outline_cache)
        except Exception:
            summary = None
    elif summary is None and USE_AZURE_BLOB:
        try:
            summary_raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/home/world_summary.json")
            outline_raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{_pockets_prefix(country)}/home/world_outline.geojson")
            summary = json.loads(summary_raw.decode("utf-8"))
            outline_gdf = _gpd_read(BytesIO(outline_raw))
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                summary_cache.write_text(json.dumps(summary), encoding="utf-8")
                outline_cache.write_bytes(outline_raw)
            except Exception:
                pass
        except Exception:
            summary = None

    if summary is None or outline_gdf is None:
        _HOME_POCKETS_CACHE = None
        return None
    _HOME_POCKETS_CACHE[country] = {"summary": summary, "outline": outline_gdf}
    return _HOME_POCKETS_CACHE[country]


def _normalize_province_summary_for_world_stats(df):
    """Normalize column names and return df suitable for summing pop_with_access/pop_without_access; None if unusable."""
    if df is None or len(df) == 0:
        return None
    df = df.copy()
    col_lower = {str(c).lower().replace(" ", "_").replace("-", "_"): c for c in df.columns}
    renames = {}
    if "province" not in df.columns:
        for alt in ("prov_name", "name_1", "adm1_en", "admin1"):
            if alt in col_lower:
                renames[col_lower[alt]] = "province"
                break
    for std, alts in (
        ("pop_with_access", ("population_with_access", "pop_with_access_30min")),
        ("pop_without_access", ("population_without_access", "pop_without_access_30min")),
    ):
        if std not in df.columns:
            for a in alts:
                if a in col_lower:
                    renames[col_lower[a]] = std
                    break
    if renames:
        df = df.rename(columns=renames)
    if "pop_with_access" not in df.columns or "pop_without_access" not in df.columns:
        return None
    return df


def _pmts_sum_30min_driving(df: pd.DataFrame) -> tuple[float, float]:
    """Sum pop_with_access / pop_without_access for driving + time + 1800s; else sum all rows (matches build_precomputed_global)."""
    if df is None or len(df) == 0:
        return 0.0, 0.0
    if "pop_with_access" not in df.columns or "pop_without_access" not in df.columns:
        return 0.0, 0.0
    mask = (
        (df.get("profile", "").astype(str).str.lower() == "driving")
        & (df.get("range_type", "").astype(str).str.lower() == "time")
        & (pd.to_numeric(df.get("range_value", 0), errors="coerce") == 1800)
    )
    if mask.any():
        sub = df.loc[mask]
        a = float(pd.to_numeric(sub["pop_with_access"], errors="coerce").fillna(0).sum())
        n = float(pd.to_numeric(sub["pop_without_access"], errors="coerce").fillna(0).sum())
    else:
        a = float(pd.to_numeric(df["pop_with_access"], errors="coerce").fillna(0).sum())
        n = float(pd.to_numeric(df["pop_without_access"], errors="coerce").fillna(0).sum())
    return a, n


def _load_pmts_30min_pop_totals(country: str) -> tuple[float, float]:
    """Read province_mode_threshold_stats.csv only; national pop for 30 min driving when province_summary/world_summary are zero."""
    for base_dir in (POCKETS_DIR, _POCKET_CACHE_DIR):
        path = base_dir / country / "summary" / "province_mode_threshold_stats.csv"
        if path.exists():
            try:
                df = pd.read_csv(path)
                return _pmts_sum_30min_driving(df)
            except Exception:
                pass
    if USE_AZURE_BLOB:
        for blob_path in (
            f"{_pockets_prefix(country)}/summary/province_mode_threshold_stats.csv",
            f"{country}/summary/province_mode_threshold_stats.csv",
        ):
            try:
                df = read_csv_from_blob(AZURE_BLOB_POPULATION, blob_path)
                if df is not None and len(df) > 0:
                    return _pmts_sum_30min_driving(df)
            except Exception:
                continue
    return 0.0, 0.0


def _load_province_summary_only(country: str):
    """Lightweight: read only province_summary.csv (no choropleth/pmts). For world stats when world_summary has 0 population."""
    for base_dir in (POCKETS_DIR, _POCKET_CACHE_DIR):
        path = base_dir / country / "summary" / "province_summary.csv"
        if path.exists():
            try:
                df = pd.read_csv(path)
                return _normalize_province_summary_for_world_stats(df)
            except Exception:
                pass
    if USE_AZURE_BLOB:
        for blob_path in (
            f"{_pockets_prefix(country)}/summary/province_summary.csv",
            f"{country}/summary/province_summary.csv",
        ):
            try:
                df = read_csv_from_blob(AZURE_BLOB_POPULATION, blob_path)
                if df is not None and len(df) > 0:
                    return _normalize_province_summary_for_world_stats(df)
            except Exception:
                continue
    return None


def _load_world_summary_only(country: str) -> dict | None:
    """Lightweight: read only world_summary.json (no outline). For world map hover and global stats."""
    # Local/cache first (works without Azure)
    for base_dir in (POCKETS_DIR, _POCKET_CACHE_DIR):
        summary_path = base_dir / country / "home" / "world_summary.json"
        if summary_path.exists():
            try:
                return json.loads(summary_path.read_text(encoding="utf-8"))
            except Exception:
                pass
    # Azure blob: try pockets path then alternate path (some pipelines use country/home/...)
    if USE_AZURE_BLOB:
        for blob_path in (
            f"{_pockets_prefix(country)}/home/world_summary.json",
            f"{country}/home/world_summary.json",
        ):
            try:
                raw = read_blob_as_bytes(AZURE_BLOB_POPULATION, blob_path, timeout=15)
                return json.loads(raw.decode("utf-8"))
            except Exception:
                continue
    return None


def get_country_aggregate_stats(country: str) -> tuple[float, float, int, float]:
    """National (pop_with_access, pop_without_access, facility_count, access_pct) for map hover and country mast.

    Same source order as _compute_world_stats per country: precomputed → world_summary → province_summary
    → PMTS 30min driving → full summary pockets → home pocket summary. Uses _summary_values for JSON keys.
    """
    c = str(country or "").strip()
    if not c:
        return 0.0, 0.0, 0, 0.0
    wj: dict | None = None
    ps = None
    try:
        pre = _load_precomputed_global()
        if isinstance(pre, dict):
            ws = (pre.get("world_summaries") or {}).get(c)
            if isinstance(ws, dict):
                a, n, f = _summary_values(ws)
                if a + n > 0:
                    t = a + n
                    return a, n, f, (100.0 * a / t) if t > 0 else 0.0
        wj = _load_world_summary_only(c)
        if isinstance(wj, dict):
            a, n, f = _summary_values(wj)
            if a + n > 0:
                t = a + n
                return a, n, f, (100.0 * a / t) if t > 0 else 0.0
        ps = _load_province_summary_only(c)
        if ps is not None and len(ps) > 0:
            a = float(pd.to_numeric(ps.get("pop_with_access", pd.Series([0])), errors="coerce").sum())
            n = float(pd.to_numeric(ps.get("pop_without_access", pd.Series([0])), errors="coerce").sum())
            if a + n > 0:
                f = int(pd.to_numeric(ps.get("facility_count", pd.Series([0])), errors="coerce").sum())
                t = a + n
                return a, n, f, (100.0 * a / t) if t > 0 else 0.0
        pmt_a, pmt_n = _load_pmts_30min_pop_totals(c)
        if pmt_a + pmt_n > 0:
            t = pmt_a + pmt_n
            f = 0
            if isinstance(wj, dict):
                _, _, f = _summary_values(wj)
            if f <= 0 and ps is not None and len(ps):
                f = int(pd.to_numeric(ps.get("facility_count", pd.Series([0])), errors="coerce").sum())
            return pmt_a, pmt_n, f, (100.0 * pmt_a / t) if t > 0 else 0.0
        try:
            bundle = _load_summary_pockets(c)
            if isinstance(bundle, dict) and bundle.get("province_summary") is not None:
                psum = bundle["province_summary"]
                if len(psum) > 0:
                    acc_col = next(
                        (col for col in psum.columns if str(col).lower().replace(" ", "_") == "pop_with_access"),
                        "pop_with_access",
                    )
                    noacc_col = next(
                        (col for col in psum.columns if str(col).lower().replace(" ", "_") == "pop_without_access"),
                        "pop_without_access",
                    )
                    fac_col = next(
                        (col for col in psum.columns if str(col).lower().replace(" ", "_") == "facility_count"),
                        "facility_count",
                    )
                    a = float(pd.to_numeric(psum.get(acc_col, pd.Series([0])), errors="coerce").sum())
                    n = float(pd.to_numeric(psum.get(noacc_col, pd.Series([0])), errors="coerce").sum())
                    if a + n > 0:
                        f = int(pd.to_numeric(psum.get(fac_col, pd.Series([0])), errors="coerce").sum())
                        t = a + n
                        return a, n, f, (100.0 * a / t) if t > 0 else 0.0
        except Exception:
            pass
        hp = _load_home_pockets(c)
        if isinstance(hp, dict):
            a, n, f = _summary_values(hp.get("summary") or {})
            t = a + n
            return a, n, f, (100.0 * a / t) if t > 0 else 0.0
    except Exception:
        pass
    return 0.0, 0.0, 0, 0.0


def _load_province_names_only(country: str) -> list[str]:
    """Lightweight: read province names from summary CSV only. For home search dropdown."""
    if not USE_AZURE_BLOB or not PREFER_AZURE_BLOB:
        return []
    try:
        raw = read_blob_as_bytes(
            AZURE_BLOB_POPULATION,
            f"{_pockets_prefix(country)}/summary/province_summary.csv",
            timeout=15,
        )
        df = pd.read_csv(BytesIO(raw), nrows=500)
        if "province" in df.columns:
            return sorted(df["province"].astype(str).str.strip().unique().tolist())
        if "prov_name" in df.columns:
            return sorted(df["prov_name"].astype(str).str.strip().unique().tolist())
        return []
    except Exception:
        return []


def _empty_geo(columns):
    return gpd.GeoDataFrame(columns=columns, geometry="geometry", crs=CRS_WGS84)

def _load_country_data(country: str) -> dict:
    # Boundaries: use resolver to pick correct blob (e.g. geo_boundaries_admin.geojson or boundaries.geojson)
    admin1_raw_local = None
    if USE_AZURE_BLOB:
        bound_blob = _select_blob_for_country(
            AZURE_BLOB_BOUNDARIES,
            country,
            ["geo_boundaries_admin.geojson", "boundaries.geojson", "_boundaries.geojson"],
        )
        if bound_blob:
            try:
                raw = read_blob_as_bytes(AZURE_BLOB_BOUNDARIES, bound_blob, timeout=300)
                admin1_raw_local = _gpd_read(BytesIO(raw))
            except Exception:
                admin1_raw_local = None
    if admin1_raw_local is None:
        try:
            admin1_raw_local = _read_geojson_local_or_blob(
                _country_filename(country, ADMIN1_SUFFIX),
                AZURE_BLOB_BOUNDARIES,
                country,
            )
        except Exception:
            admin1_raw_local = _read_geojson_local_or_blob(
                _country_filename(country, "boundaries.geojson"),
                AZURE_BLOB_BOUNDARIES,
                country,
            )
    name_col = next(
        (c for c in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"] if c in admin1_raw_local.columns),
        None,
    )
    if name_col is None:
        raise ValueError("Admin-1 file must contain a province name column (e.g., NAME_1).")
    admin1_local = admin1_raw_local.rename(columns={name_col: "province"}).drop_duplicates(subset="province").copy()
    admin1_local["province"] = admin1_local["province"].astype(str).str.strip()
    admin1_local["area_km2"] = (admin1_local.geometry.to_crs(3857).area / 1e6).round(2)

    # Facilities: use resolver to pick correct blob (current_hospitals.geojson or _facilities_data.geojson)
    current_fac_local = None
    if USE_AZURE_BLOB:
        fac_blob = _select_blob_for_country(
            AZURE_BLOB_FACILITIES,
            country,
            ["current_hospitals.geojson", "facilities_data.geojson", "_facilities_data.geojson"],
        )
        if fac_blob:
            try:
                raw = read_blob_as_bytes(AZURE_BLOB_FACILITIES, fac_blob, timeout=300)
                current_fac_local = _gpd_read(BytesIO(raw))
            except Exception:
                current_fac_local = None
    if current_fac_local is None:
        try:
            current_fac_local = _read_geojson_local_or_blob(
                _country_filename(country, FACILITIES_SUFFIX),
                AZURE_BLOB_FACILITIES,
                country,
            )
        except Exception:
            try:
                fac_names = list_blob_names(AZURE_BLOB_FACILITIES, f"{country}/")
                fac_blob = next(
                    (n for n in fac_names if n.lower().endswith("_facilities_data.geojson") or n.lower().endswith("current_hospitals.geojson")),
                    None,
                )
                if fac_blob:
                    raw = read_blob_as_bytes(AZURE_BLOB_FACILITIES, fac_blob)
                    current_fac_local = _gpd_read(BytesIO(raw))
                else:
                    current_fac_local = _empty_geo(["geometry"])
            except Exception:
                current_fac_local = _empty_geo(["geometry"])
    _drop_sjoin_index_cols(current_fac_local, admin1_local)
    try:
        if len(current_fac_local) > 0 and hasattr(current_fac_local, "geometry"):
            current_fac_local = current_fac_local.copy()
            current_fac_local["lon"] = pd.to_numeric(current_fac_local.geometry.x, errors="coerce")
            current_fac_local["lat"] = pd.to_numeric(current_fac_local.geometry.y, errors="coerce")
            current_fac_local.dropna(subset=["lon", "lat"], inplace=True)
    except Exception:
        pass

    if SKIP_POP_ALL:
        access_gdf_local = _empty_geo(["profile", "range_type", "range_value", "population", "geometry"])
        no_access_gdf_local = _empty_geo(["profile", "range_type", "range_value", "population", "geometry"])
        pop_all_local = _empty_geo(["geometry", "color", "profile", "range_type", "range_value", "population", "has_access", "lon", "lat"])
    else:
        access_gdf_local = _read_geojson_local_or_blob(
            _country_filename(country, POP_ACCESS_SUFFIX),
            AZURE_BLOB_POPULATION,
            country,
        )
        try:
            no_access_gdf_local = _read_geojson_local_or_blob(
                _country_filename(country, POP_NOACCESS_SUFFIX),
                AZURE_BLOB_POPULATION,
                country,
            )
        except Exception:
            no_access_gdf_local = _empty_geo(["profile", "range_type", "range_value", "population", "geometry"])
        if len(access_gdf_local):
            access_gdf_local = access_gdf_local.copy()
            access_gdf_local["color"] = [[0, 200, 0]] * len(access_gdf_local)
            access_gdf_local["has_access"] = True
        if len(no_access_gdf_local):
            no_access_gdf_local = no_access_gdf_local.copy()
            no_access_gdf_local["color"] = [[255, 0, 0]] * len(no_access_gdf_local)
            no_access_gdf_local["has_access"] = False
        if len(access_gdf_local) or len(no_access_gdf_local):
            frames = []
            if len(access_gdf_local):
                frames.append(access_gdf_local)
            if len(no_access_gdf_local):
                frames.append(no_access_gdf_local)
            pop_all_local = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs=CRS_WGS84)
        else:
            pop_all_local = _empty_geo(["geometry", "color", "profile", "range_type", "range_value", "population", "has_access", "lon", "lat"])

    summary_bundle = _load_summary_pockets(country)
    if isinstance(summary_bundle, dict):
        province_summary_local = summary_bundle.get("province_summary")
        choropleth_gdf_local = summary_bundle.get("choropleth_gdf")
        pmts_local = summary_bundle.get("province_mode_threshold_stats")
    else:
        province_summary_local = pd.DataFrame()
        choropleth_gdf_local = gpd.GeoDataFrame()
        pmts_local = pd.DataFrame()
        # Fallback: when we have admin1 but no summary, build minimal choropleth so map and stats still render
        if len(admin1_local) > 0 and "province" in admin1_local.columns:
            provinces = admin1_local["province"].unique().tolist()
            province_summary_local = pd.DataFrame({
                "province": provinces,
                "pop_with_access": 0.0,
                "pop_without_access": 0.0,
                "total": 0.0,
                "access_pct": 0.0,
                "no_access_pct": 100.0,
                "facility_count": 0,
            })
            fac_joined = gpd.sjoin(current_fac_local, admin1_local[["province", "geometry"]], how="left", predicate="within")
            fac_count = fac_joined.groupby("province").size().reset_index(name="facility_count")
            province_summary_local = province_summary_local.merge(fac_count, on="province", how="left").fillna({"facility_count": 0})
            choropleth_gdf_local = admin1_local.merge(province_summary_local, on="province", how="left")

    home_pockets_local = _load_home_pockets(country)

    try:
        nat_access = float(province_summary_local["pop_with_access"].sum()) if "pop_with_access" in province_summary_local.columns else 0.0
        nat_noaccess = float(province_summary_local["pop_without_access"].sum()) if "pop_without_access" in province_summary_local.columns else 0.0
        nat_fac = int(province_summary_local["facility_count"].sum()) if "facility_count" in province_summary_local.columns else 0
    except Exception:
        nat_access = 0.0
        nat_noaccess = 0.0
        nat_fac = 0
    total = nat_access + nat_noaccess
    access_pct = (100.0 * nat_access / total) if total > 0 else 0.0

    return {
        "admin1": admin1_local,
        "current_fac": current_fac_local,
        "access_gdf": access_gdf_local,
        "no_access_gdf": no_access_gdf_local,
        "pop_all": pop_all_local,
        "province_summary": province_summary_local if province_summary_local is not None else pd.DataFrame(),
        "choropleth_gdf": choropleth_gdf_local if choropleth_gdf_local is not None else gpd.GeoDataFrame(),
        "pareto_df": pd.DataFrame(
            columns=["province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct", "hosp_ids", "locations"]
        ),
        "province_mode_threshold_stats": pmts_local if pmts_local is not None else pd.DataFrame(),
        "home_pockets": home_pockets_local,
        "_cached_stats": {
            "nat_access": nat_access,
            "nat_noaccess": nat_noaccess,
            "nat_fac": nat_fac,
            "tl_access_pct": access_pct,
        },
    }

if _SKIP_HEAVY_STARTUP:
    # Minimal placeholders so app starts without blob at import (Azure); callbacks load real data.
    admin1 = gpd.GeoDataFrame(columns=["province", "geometry", "area_km2"], geometry="geometry", crs=CRS_WGS84)
    summary = pd.DataFrame(columns=["province", "pop_with_access", "pop_without_access", "total", "access_pct", "no_access_pct"])
    access_gdf = gpd.GeoDataFrame(columns=["profile", "range_type", "range_value", "population", "geometry"], geometry="geometry", crs=CRS_WGS84)
    no_access_gdf = gpd.GeoDataFrame(columns=["profile", "range_type", "range_value", "population", "geometry"], geometry="geometry", crs=CRS_WGS84)
    access_30min = gpd.GeoDataFrame(columns=["profile", "range_type", "range_value", "population", "geometry"], geometry="geometry", crs=CRS_WGS84)
    noacc_30min = gpd.GeoDataFrame(columns=["profile", "range_type", "range_value", "population", "geometry"], geometry="geometry", crs=CRS_WGS84)
    access_joined = access_30min
    no_access_joined = noacc_30min
    access_stats = pd.DataFrame(columns=["province", "pop_with_access"])
    no_access_stats = pd.DataFrame(columns=["province", "pop_without_access"])
    summary = pd.merge(access_stats, no_access_stats, on="province", how="outer").fillna(0)
    if len(summary):
        summary["total"] = summary["pop_with_access"].fillna(0) + summary["pop_without_access"].fillna(0)
        summary["access_pct"] = np.where(summary["total"] > 0, 100.0 * summary["pop_with_access"] / summary["total"], 0.0)
        summary["no_access_pct"] = 100.0 - summary["access_pct"]
    else:
        summary["total"] = pd.Series(dtype=float)
        summary["access_pct"] = pd.Series(dtype=float)
        summary["no_access_pct"] = pd.Series(dtype=float)
    current_fac = gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs=CRS_WGS84)
    fac_count = pd.DataFrame(columns=["province", "facility_count"])
    province_summary = summary.merge(fac_count, on="province", how="left")
    if "area_km2" in admin1.columns:
        province_summary = province_summary.merge(admin1[["province", "area_km2"]], on="province", how="left")
    province_summary = province_summary.fillna({"facility_count": 0})
    choropleth_gdf = admin1.merge(province_summary, on="province", how="left")
    pop_all = gpd.GeoDataFrame(columns=["geometry", "color", "profile", "range_type", "range_value", "population", "has_access", "lon", "lat"], geometry="geometry", crs=CRS_WGS84)
    province_mode_threshold_stats = pd.DataFrame(columns=["province", "profile", "range_type", "range_value", "pop_with_access", "pop_without_access", "total", "access_pct", "no_access_pct", "facility_count"])
    dynamic_stats_df = province_mode_threshold_stats
    pareto_df = pd.DataFrame(columns=["province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct", "hosp_ids", "locations"])
    _nat_access = 0.0
    _nat_noaccess = 0.0
    _nat_fac = 0
    _tl_total_pop = 0.0
    _tl_access_pct = 0.0
    _COUNTRY_DATA_CACHE[_country_name] = {
        "admin1": admin1,
        "current_fac": current_fac,
        "access_gdf": access_gdf,
        "no_access_gdf": no_access_gdf,
        "pop_all": pop_all,
        "province_summary": province_summary,
        "choropleth_gdf": choropleth_gdf,
        "pareto_df": pareto_df,
        "province_mode_threshold_stats": province_mode_threshold_stats,
        "home_pockets": None,
        "_cached_stats": {"nat_access": 0.0, "nat_noaccess": 0.0, "nat_fac": 0, "tl_access_pct": 0.0},
    }
else:
    admin1_raw = _read_geojson_local_or_blob(ADMIN1_PATH, AZURE_BLOB_BOUNDARIES, _country_name)

    _name_col = next(
        (c for c in ["NAME_1", "name_1", "prov_name", "province", "ADM1_EN", "adm1_en"] if c in admin1_raw.columns),
        None,
    )
    if _name_col is None:
        raise ValueError("Admin-1 file must contain a province name column (e.g., NAME_1).")

    admin1 = admin1_raw.rename(columns={_name_col: "province"}).drop_duplicates(subset="province").copy()
    admin1["province"] = admin1["province"].astype(str).str.strip()
    admin1["area_km2"] = (admin1.geometry.to_crs(3857).area / 1e6).round(2)

    if SKIP_POP_ALL:
        access_gdf = gpd.GeoDataFrame(
            columns=["profile", "range_type", "range_value", "population", "geometry"],
            geometry="geometry",
            crs=CRS_WGS84,
        )
        no_access_gdf = gpd.GeoDataFrame(
            columns=["profile", "range_type", "range_value", "population", "geometry"],
            geometry="geometry",
            crs=CRS_WGS84,
        )
    else:
        access_gdf = _read_geojson_local_or_blob(POP_ACCESS_PATH, AZURE_BLOB_POPULATION, _country_name)
        try:
            no_access_gdf = _read_geojson_local_or_blob(POP_NOACCESS_PATH, AZURE_BLOB_POPULATION, _country_name)
        except Exception:
            no_access_gdf = gpd.GeoDataFrame(
                columns=["profile", "range_type", "range_value", "population", "geometry"],
                geometry="geometry",
                crs=CRS_WGS84,
            )
    
_PROFILE_MAP = {
    "driving-car": "driving",
    "car": "driving",
    "drive": "driving",
    "foot": "walking",
    "foot-walking": "walking",
    "pedestrian": "walking",
}
_RANGE_TYPE_MAP = {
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
    out["profile"] = out["profile"].astype(str).str.strip().str.lower().replace(_PROFILE_MAP)
    out["range_type"] = out["range_type"].astype(str).str.strip().str.lower().replace(_RANGE_TYPE_MAP)
    out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
    out["population"] = pd.to_numeric(out["population"], errors="coerce").fillna(0)
    keep = ["profile", "range_type", "range_value", "population", "geometry"]
    return out[keep]


if not SKIP_POP_ALL:
    access_gdf = _norm_cols(access_gdf)
    no_access_gdf = _norm_cols(no_access_gdf) if len(no_access_gdf) else no_access_gdf
    
    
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

if not _SKIP_HEAVY_STARTUP:
    # Default-country data loading (blob/local); skipped when SKIP_HEAVY_STARTUP
    if not SKIP_POP_ALL:
        access_gdf = _norm_cols(access_gdf)
        no_access_gdf = _norm_cols(no_access_gdf) if len(no_access_gdf) else no_access_gdf

    access_30min = filter_population(access_gdf, mode="driving", kind="time", value_seconds=1800)
    noacc_30min = filter_population(no_access_gdf, mode="driving", kind="time", value_seconds=1800) if len(no_access_gdf) else no_access_gdf

    _drop_sjoin_index_cols(access_30min, noacc_30min, admin1)
    
    access_joined = (
        gpd.sjoin(access_30min, admin1[["province", "geometry"]], how="left", predicate="within")
        if len(access_30min) else access_30min
    )
    no_access_joined = (
        gpd.sjoin(noacc_30min, admin1[["province", "geometry"]], how="left", predicate="within")
        if len(noacc_30min) else noacc_30min
    )
    
    if len(access_joined):
        access_stats = (
            access_joined.groupby("province", as_index=False)["population"]
            .sum()
            .rename(columns={"population": "pop_with_access"})
        )
    else:
        access_stats = pd.DataFrame(columns=["province", "pop_with_access"])
    
    if len(no_access_joined):
        no_access_stats = (
            no_access_joined.groupby("province", as_index=False)["population"]
            .sum()
            .rename(columns={"population": "pop_without_access"})
        )
    else:
        no_access_stats = pd.DataFrame(columns=["province", "pop_without_access"])
    
    summary = pd.merge(access_stats, no_access_stats, on="province", how="outer").fillna(0)
    summary["pop_with_access"] = pd.to_numeric(summary["pop_with_access"], errors="coerce").fillna(0.0)
    summary["pop_without_access"] = pd.to_numeric(summary["pop_without_access"], errors="coerce").fillna(0.0)
    summary["total"] = summary["pop_with_access"] + summary["pop_without_access"]
    summary["access_pct"] = np.where(
        summary["total"] > 0,
        100.0 * summary["pop_with_access"] / summary["total"],
        0.0,
    ).round(2)
    summary["no_access_pct"] = (100.0 - summary["access_pct"]).round(2)
    
    current_fac = _read_geojson_local_or_blob(FACILITIES_PATH, AZURE_BLOB_FACILITIES, _country_name)
    _drop_sjoin_index_cols(current_fac, admin1)
    
    fac_joined = gpd.sjoin(current_fac, admin1[["province", "geometry"]], how="left", predicate="within")
    fac_count = fac_joined.groupby("province").size().reset_index(name="facility_count")
    
    province_summary = (
        summary.merge(fac_count, on="province", how="left")
        .merge(admin1[["province", "area_km2"]], on="province", how="left")
        .fillna({"facility_count": 0})
    )
    choropleth_gdf = admin1.merge(province_summary, on="province", how="left")
    
    if len(access_gdf):
        access_gdf = access_gdf.copy()
        access_gdf["color"] = [[0, 200, 0]] * len(access_gdf)
        access_gdf["has_access"] = True
    
    if len(no_access_gdf):
        no_access_gdf = no_access_gdf.copy()
        no_access_gdf["color"] = [[255, 0, 0]] * len(no_access_gdf)
        no_access_gdf["has_access"] = False
    
    if SKIP_POP_ALL:
        pop_all = gpd.GeoDataFrame(
            columns=["geometry", "color", "profile", "range_type", "range_value", "population", "has_access", "lon", "lat"],
            geometry="geometry",
            crs=CRS_WGS84,
        )
        _summary = _load_summary_pockets()
        if isinstance(_summary, dict):
            province_summary = _summary["province_summary"]
            choropleth_gdf = _summary["choropleth_gdf"]
            province_mode_threshold_stats = _summary["province_mode_threshold_stats"]
        else:
            province_summary = pd.DataFrame(columns=["province", "pop_with_access", "pop_without_access", "facility_count"])
            choropleth_gdf = gpd.GeoDataFrame()
            province_mode_threshold_stats = pd.DataFrame(
                columns=[
                    "province", "profile", "range_type", "range_value",
                    "pop_with_access", "pop_without_access", "total",
                    "access_pct", "no_access_pct", "facility_count",
                ]
            )
        dynamic_stats_df = province_mode_threshold_stats
    else:
        _frames = [df for df in (access_gdf, no_access_gdf) if isinstance(df, gpd.GeoDataFrame) and len(df)]
        if _frames:
            pop_all = gpd.GeoDataFrame(pd.concat(_frames, ignore_index=True), geometry="geometry", crs=CRS_WGS84)
        else:
            pop_all = gpd.GeoDataFrame(
                columns=["geometry", "color", "profile", "range_type", "range_value", "population", "has_access"],
                geometry="geometry",
                crs=CRS_WGS84,
            )
    
        if len(pop_all):
            pop_all["lon"] = pop_all.geometry.x
            pop_all["lat"] = pop_all.geometry.y
    
        _drop_sjoin_index_cols(pop_all, admin1)
    
        if len(pop_all):
            pop_base = pop_all[["geometry", "color", "profile", "range_type", "range_value", "population", "has_access"]].copy()
            pop_joined_all = gpd.sjoin(pop_base, admin1[["province", "geometry"]], how="left", predicate="within")
    
            pop_joined_all["province"] = pop_joined_all["province"].astype(str).str.strip()
            pop_joined_all["profile"] = pop_joined_all["profile"].astype(str).str.strip().str.lower()
            pop_joined_all["range_type"] = pop_joined_all["range_type"].astype(str).str.strip().str.lower()
            pop_joined_all["range_value"] = pd.to_numeric(pop_joined_all["range_value"], errors="coerce")
            pop_joined_all["population"] = pd.to_numeric(pop_joined_all["population"], errors="coerce").fillna(0)
            pop_joined_all["has_access"] = pop_joined_all["has_access"].astype(bool)
    
            pop_joined_all = pop_joined_all.dropna(subset=["province", "profile", "range_type", "range_value"])
    
            grp = (
                pop_joined_all.groupby(["province", "profile", "range_type", "range_value", "has_access"], as_index=False)["population"]
                .sum()
            )
    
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
            province_mode_threshold_stats["access_pct"] = np.where(
                province_mode_threshold_stats["total"] > 0,
                100.0 * province_mode_threshold_stats["pop_with_access"] / province_mode_threshold_stats["total"],
                0.0,
            )
            province_mode_threshold_stats["no_access_pct"] = 100.0 - province_mode_threshold_stats["access_pct"]
    
            province_mode_threshold_stats = province_mode_threshold_stats.merge(fac_count, on="province", how="left").fillna({"facility_count": 0})
            province_mode_threshold_stats["facility_count"] = pd.to_numeric(province_mode_threshold_stats["facility_count"], errors="coerce").fillna(0).astype(int)
    
            dynamic_stats_df = province_mode_threshold_stats
        else:
            province_mode_threshold_stats = pd.DataFrame(
                columns=[
                    "province", "profile", "range_type", "range_value",
                    "pop_with_access", "pop_without_access", "total",
                    "access_pct", "no_access_pct", "facility_count",
                ]
            )
            dynamic_stats_df = province_mode_threshold_stats
    
    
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
    
    
    def _norm_pareto_csv(path: str) -> pd.DataFrame:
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
        out["profile"] = out["profile"].astype(str).str.strip().str.lower().replace(_PROFILE_MAP)
        out["range_type"] = out["range_type"].astype(str).str.strip().str.lower().replace(_RANGE_TYPE_MAP)
        out["range_value"] = pd.to_numeric(out["range_value"], errors="coerce")
        out["num_facilities"] = pd.to_numeric(out["num_facilities"], errors="coerce").fillna(0).astype(int)
        out["coverage_pct"] = pd.to_numeric(out["coverage_pct"], errors="coerce")
        out["hosp_ids"] = out["hosp_ids"].apply(_parse_hosp_ids) if "hosp_ids" in out.columns else [[] for _ in range(len(out))]
        out["locations"] = out["locations"].apply(_parse_locations)
    
        return out
    
    
    pareto_df = pd.DataFrame(
        columns=["province", "profile", "range_type", "range_value", "num_facilities", "coverage_pct", "hosp_ids", "locations"]
    )
    
    # Calculate national stats
    try:
        _nat_access = float(province_summary["pop_with_access"].sum()) if "pop_with_access" in province_summary.columns else 0.0
        _nat_noaccess = float(province_summary["pop_without_access"].sum()) if "pop_without_access" in province_summary.columns else 0.0
        _nat_fac = int(province_summary["facility_count"].sum()) if "facility_count" in province_summary.columns else 0
    except Exception:
        _nat_access = 0.0
        _nat_noaccess = 0.0
        _nat_fac = 0
    _tl_total_pop = _nat_access + _nat_noaccess
    _tl_access_pct = (100.0 * _nat_access / _tl_total_pop) if _tl_total_pop > 0 else 0.0
    
    # Prepare facilities for PyDeck
    try:
        if len(current_fac) > 0 and hasattr(current_fac, 'geometry'):
            current_fac["lon"] = current_fac.geometry.x
            current_fac["lat"] = current_fac.geometry.y
            current_fac["lon"] = pd.to_numeric(current_fac["lon"], errors="coerce")
            current_fac["lat"] = pd.to_numeric(current_fac["lat"], errors="coerce")
            current_fac.dropna(subset=["lon", "lat"], inplace=True)
    except Exception as e:
        print(f"Warning: Could not prepare facilities data: {e}")
    
    try:
        if len(pop_all) > 0:
            pop_all["lon"] = pd.to_numeric(pop_all["lon"], errors="coerce")
            pop_all["lat"] = pd.to_numeric(pop_all["lat"], errors="coerce")
            pop_all.dropna(subset=["lon", "lat"], inplace=True)
    except Exception as e:
        print(f"Warning: Could not prepare population data: {e}")
    
    # Seed default country cache
    _COUNTRY_DATA_CACHE[_country_name] = {
        "admin1": admin1,
        "current_fac": current_fac,
        "access_gdf": access_gdf,
        "no_access_gdf": no_access_gdf,
        "pop_all": pop_all,
        "province_summary": province_summary,
        "choropleth_gdf": choropleth_gdf,
        "pareto_df": pareto_df,
        "province_mode_threshold_stats": province_mode_threshold_stats,
        "home_pockets": _load_home_pockets(_country_name),
        "_cached_stats": {
            "nat_access": _nat_access,
            "nat_noaccess": _nat_noaccess,
            "nat_fac": _nat_fac,
            "tl_access_pct": _tl_access_pct,
        },
    }

# ============================================================================
# Helper Functions
# ============================================================================
def fmt_int(x):
    try:
        return f"{int(round(float(x))):,}"
    except Exception:
        return "-"

def load_image_as_datauri(filename: str) -> str:
    """Load image and return as data URI"""
    p = Path(filename)
    if p.exists():
        b = p.read_bytes()
        enc = base64.b64encode(b).decode("utf-8")
        ext = p.suffix.lower()
        if ext == ".svg":
            return f"data:image/svg+xml;base64,{enc}"
        elif ext in [".png", ".jpg", ".jpeg"]:
            mime = "image/png" if ext == ".png" else "image/jpeg"
            return f"data:{mime};base64,{enc}"
    return None


def build_choropleth_figure(chloro_df, admin1_df):
    try:
        if chloro_df is None or admin1_df is None or len(chloro_df) == 0 or len(admin1_df) == 0:
            return go.Figure()
        choropleth_geojson = json.loads(chloro_df.to_json())
        for f in choropleth_geojson.get("features", []):
            f["id"] = f.get("properties", {}).get("province")
        minx, miny, maxx, maxy = admin1_df.total_bounds
        map_center = {"lat": float((miny + maxy) / 2.0), "lon": float((minx + maxx) / 2.0)}
        fig = px.choropleth(
            chloro_df,
            geojson=choropleth_geojson,
            locations="province",
            featureidkey="properties.province",
            color="access_pct",
            hover_name=None,
            hover_data={},
            color_continuous_scale=[
                [0.00, "#005c00"], [0.20, "#227d22"], [0.40, "#008200"],
                [0.60, "#4faa4f"], [0.80, "#339b33"], [1.00, "#8ac68a"],
            ],
        )
        fig.update_geos(
            fitbounds="locations",
            center=map_center,
            showframe=False,
            showcoastlines=False,
            showland=True,
            landcolor="#eef2f7",
            bgcolor="rgba(0,0,0,0)",
        )
        fig.update_layout(
            margin={"r": 0, "t": 0, "l": 0, "b": 0},
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            coloraxis_showscale=False,
            clickmode="event+select",
        )
        return fig
    except Exception:
        return go.Figure()

# ============================================================================
# Initialize Dash App
# ============================================================================
PORT = int(os.getenv("PORT", "8050"))

app = Dash(
    __name__,
    external_stylesheets=[BOOTSTRAP_THEME],
    suppress_callback_exceptions=True,
    assets_folder=str(PROJECT_ROOT / "assets"),
)
server = app.server


@server.route("/health")
def health_check():
    """Health check endpoint for Azure startup probe."""
    return "OK", 200


@server.route("/debug/pockets")
def debug_pockets():
    """Debug pocket availability and summary stats."""
    _summary = _load_summary_pockets()
    province_summary = _summary.get("province_summary") if isinstance(_summary, dict) else None
    choropleth = _summary.get("choropleth_gdf") if isinstance(_summary, dict) else None
    pmts = _summary.get("province_mode_threshold_stats") if isinstance(_summary, dict) else None
    return jsonify({
        "build_id": APP_BUILD_ID,
        "skip_pop_all": SKIP_POP_ALL,
        "use_azure_blob": USE_AZURE_BLOB,
        "has_summary_pockets": isinstance(_summary, dict),
        "province_summary_rows": int(len(province_summary)) if province_summary is not None else 0,
        "choropleth_rows": int(len(choropleth)) if choropleth is not None else 0,
        "pmts_rows": int(len(pmts)) if pmts is not None else 0,
        "province_summary_cols": list(province_summary.columns) if province_summary is not None else [],
        "choropleth_cols": list(choropleth.columns) if choropleth is not None else [],
        "pmts_cols": list(pmts.columns) if pmts is not None else [],
    })

@server.route("/debug/stats")
@server.route("/debug/stats/")
def debug_stats():
    """Return cached world stats from data pockets (precomputed or world_summary/province_summary)."""
    refresh = request.args.get("refresh", "").lower() in ("1", "true", "yes")
    cache = get_cached_world_stats(refresh=refresh)
    try:
        countries_list = list_available_countries(refresh_seconds=0)
    except Exception:
        countries_list = []
    precomp = _load_precomputed_global()
    out = dict(cache)
    out["diagnostics"] = {
        "precomputed_loaded": isinstance(precomp, dict) and "world_summaries" in (precomp or {}),
        "precomputed_last_error": _PRECOMPUTED_LAST_ERROR,
        "countries_count": len(countries_list),
        "use_azure_blob": USE_AZURE_BLOB,
        "viz_allowed_countries": _VIZ_ALLOWED_RAW or None,
    }
    out["per_country_sample"] = _LAST_WORLD_STATS_DEBUG
    return jsonify(out)


@server.route("/debug/countries")
@server.route("/debug/countries/")
def debug_countries():
    """Debug available countries from blob."""
    return jsonify({
        "use_azure_blob": USE_AZURE_BLOB,
        "default_country": DEFAULT_COUNTRY,
        "available_countries": list_available_countries(refresh_seconds=0),
    })

@server.route("/debug/province")
def debug_province():
    """Debug province-level data availability."""
    name = request.args.get("name", "")
    mode = request.args.get("mode", "driving")
    time_sec = request.args.get("time_sec", "1800")
    dist_km = request.args.get("dist_km", "")
    key = _normalize_province_key(name)
    try:
        time_val = int(float(time_sec)) if time_sec not in (None, "", "null") else None
    except Exception:
        time_val = None
    try:
        dist_val = float(dist_km) if dist_km not in (None, "", "null") else None
    except Exception:
        dist_val = None

    admin_match = admin1[admin1["province"] == key] if "province" in admin1.columns else admin1.iloc[0:0]
    pop_pocket = _load_province_pop_pocket(key)
    pop_filtered = _filter_pop_by_threshold(pop_pocket, mode=mode, time_sec=time_val, dist_km=dist_val) if pop_pocket is not None else None
    pareto_df = _load_pareto_pocket(key)
    pmts = province_mode_threshold_stats if isinstance(province_mode_threshold_stats, pd.DataFrame) else pd.DataFrame()
    summary_row = None
    if isinstance(province_summary, pd.DataFrame) and len(province_summary) > 0 and "province" in province_summary.columns:
        match = province_summary.loc[province_summary["province"] == key]
        if not match.empty:
            summary_row = match.iloc[0].to_dict()

    pop_blob_bytes = None
    pop_blob_error = None
    pareto_blob_bytes = None
    pareto_blob_error = None
    if USE_AZURE_BLOB and key:
        try:
            pop_blob_bytes = len(read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{POCKETS_PREFIX}/province_pop/{key}.csv"))
        except Exception as e:
            pop_blob_error = str(e)
        try:
            pareto_blob_bytes = len(read_blob_as_bytes(AZURE_BLOB_POPULATION, f"{POCKETS_PREFIX}/pareto/{key}.csv"))
        except Exception as e:
            pareto_blob_error = str(e)

    return jsonify({
        "input_name": name,
        "normalized_name": key,
        "admin1_rows": int(len(admin_match)),
        "summary_row": summary_row,
        "pop_pocket_rows": int(len(pop_pocket)) if isinstance(pop_pocket, pd.DataFrame) else 0,
        "pop_filtered_rows": int(len(pop_filtered)) if isinstance(pop_filtered, pd.DataFrame) else 0,
        "pop_cols": list(pop_pocket.columns) if isinstance(pop_pocket, pd.DataFrame) else [],
        "pareto_rows": int(len(pareto_df)) if isinstance(pareto_df, pd.DataFrame) else 0,
        "pareto_cols": list(pareto_df.columns) if isinstance(pareto_df, pd.DataFrame) else [],
        "pmts_rows": int(len(pmts)) if isinstance(pmts, pd.DataFrame) else 0,
        "pop_blob_bytes": pop_blob_bytes,
        "pop_blob_error": pop_blob_error,
        "pareto_blob_bytes": pareto_blob_bytes,
        "pareto_blob_error": pareto_blob_error,
    })

# Serve images: local assets folder first, then Azure blob "assets" container (use app dir so it works from any cwd)
BASE_DIR = PROJECT_ROOT
IMAGE_DIR = BASE_DIR / "assets" / "images"
if not IMAGE_DIR.exists():
    IMAGE_DIR = BASE_DIR / "assets"
if not IMAGE_DIR.exists():
    IMAGE_DIR = BASE_DIR

def serve_image(filename: str):
    # Normalize: strip leading slash and decode path
    name = filename.lstrip("/").replace("\\", "/")
    local_path = IMAGE_DIR / name
    if local_path.exists():
        return send_from_directory(IMAGE_DIR, name)
    if USE_AZURE_BLOB:
        # Try exact blob name first (assets container stores files at root)
        for blob_name in [name, f"assets/{name}", name.split("/")[-1]]:
            try:
                raw = read_blob_as_bytes(AZURE_STORAGE_CONTAINER_ASSETS, blob_name)
                mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                return send_file(BytesIO(raw), mimetype=mime)
            except Exception:
                continue
        # Fallback: find blob by basename (case-insensitive)
        try:
            all_blobs = list_blob_names(AZURE_STORAGE_CONTAINER_ASSETS, "")
            base = Path(name).name
            for b in all_blobs or []:
                if Path(b).name.lower() == base.lower():
                    raw = read_blob_as_bytes(AZURE_STORAGE_CONTAINER_ASSETS, b)
                    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                    return send_file(BytesIO(raw), mimetype=mime)
        except Exception:
            pass
    if (BASE_DIR / name).exists():
        return send_from_directory(BASE_DIR, name)
    return send_from_directory(IMAGE_DIR, name)

if "images_serve" not in {rule.endpoint for rule in app.server.url_map.iter_rules()}:
    app.server.add_url_rule(
        "/images/<path:filename>",
        endpoint="images_serve",
        view_func=serve_image,
    )

def img_src(filename: str) -> str:
    return f"/images/{quote(filename)}"

ASSETS = {
    "pisa_logo": img_src("PISA logo.svg"),
    "dotted_map": img_src("Dotted map.svg"),
    "docs_roads": img_src("Docs, roads.svg"),
    "badge_world": img_src("Countries Icon.svg"),
    "badge_facilities": img_src("Facilities Icon.svg"),
    "badge_access": img_src("Pop with access.svg"),
    "simulation_icon": img_src("Simulation icon.svg"),
    "company_logo": img_src("Company-logo.svg"),
    "abw_logo": img_src("ABW Logo BlueGreen SVG.svg"),
    "heineken_logo": img_src("Company-logo.svg"),  # Heineken logo (using company logo as fallback)
    "ortec_logo": img_src("Ortec logo.png"),
    "uva_logo": img_src("UVA logo.png"),
}

# Icon data for PyDeck - lazy loading to avoid blocking startup
_icon_data_cache = None

def get_icon_data():
    """Get icon data, loading lazily to avoid blocking startup"""
    global _icon_data_cache
    if _icon_data_cache is None:
        try:
            base = os.getenv("WEBSITE_HOSTNAME")
            if base:
                current_url = f"https://{base}/images/location-2955.png"
                proposed_url = f"https://{base}/images/hospital-location-pin-10718.png"
            else:
                current_url = "/images/location-2955.png"
                proposed_url = "/images/hospital-location-pin-10718.png"
            _icon_data_cache = {
                "current": {"url": current_url, "width": 48, "height": 48, "anchorY": 48},
                "proposed": {"url": proposed_url, "width": 56, "height": 56, "anchorY": 56},
            }
        except Exception as e:
            print(f"Warning: Could not load icon data: {e}")
            _icon_data_cache = {
                "current": {"url": "data:image/svg+xml;utf8,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24'%3E%3Ccircle cx='12' cy='12' r='8' fill='white'/%3E%3C/svg%3E", "width": 20, "height": 20, "anchorY": 20},
                "proposed": {"url": "data:image/svg+xml;utf8,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24'%3E%3Ccircle cx='12' cy='12' r='8' fill='white'/%3E%3C/svg%3E", "width": 24, "height": 24, "anchorY": 24},
            }
    return _icon_data_cache

# Initialize icon_data variable for backward compatibility (lazy loaded, won't block startup)
# Don't call get_icon_data() here - it will be called when needed
icon_data = {
    "current": {"url": "data:image/svg+xml;utf8,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24'%3E%3Ccircle cx='12' cy='12' r='8' fill='white'/%3E%3C/svg%3E", "width": 20, "height": 20, "anchorY": 20},
    "proposed": {"url": "data:image/svg+xml;utf8,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24'%3E%3Ccircle cx='12' cy='12' r='8' fill='white'/%3E%3C/svg%3E", "width": 24, "height": 24, "anchorY": 24},
}

# ============================================================================
# Create Choropleth Map
# ============================================================================
try:
    if len(choropleth_gdf) > 0 and len(admin1) > 0:
        choropleth_geojson = json.loads(choropleth_gdf.to_json())
        for f in choropleth_geojson["features"]:
            f["id"] = f["properties"]["province"]

        choropleth_gdf = choropleth_gdf.copy()
        choropleth_gdf["__prov__"] = choropleth_gdf["province"]
        choropleth_gdf["__acc__"] = pd.to_numeric(choropleth_gdf["access_pct"], errors="coerce").fillna(0.0)
        choropleth_gdf["__pop__"] = pd.to_numeric(choropleth_gdf["total"], errors="coerce").fillna(0.0)
        choropleth_gdf["__fac__"] = pd.to_numeric(choropleth_gdf["facility_count"], errors="coerce").fillna(0.0)

        GREEN_SCALE = [
            [0.00, HEINEKEN_700],
            [0.20, "#227d22"],
            [0.40, HEINEKEN_500],
            [0.60, "#4faa4f"],
            [0.80, HEINEKEN_400],
            [1.00, "#8ac68a"],
        ]

        minx, miny, maxx, maxy = admin1.total_bounds
        map_center = {"lat": float((miny + maxy) / 2.0), "lon": float((minx + maxx) / 2.0)}

        choropleth_fig = px.choropleth_mapbox(
            choropleth_gdf,
            geojson=choropleth_geojson,
            locations="province",
            featureidkey="properties.province",
            color="access_pct",
            hover_name=None,
            hover_data={},
            color_continuous_scale=GREEN_SCALE,
            mapbox_style="open-street-map",
            center=map_center,
            zoom=6.8,
            opacity=0.85,
        )

        choropleth_fig.update_layout(
            margin={"r": 0, "t": 0, "l": 0, "b": 0},
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            coloraxis_showscale=False,
            clickmode="event+select",
        )

        choropleth_fig.update_traces(
            customdata=choropleth_gdf[["__prov__", "__acc__", "__pop__", "__fac__"]].values,
            hovertemplate="<b>%{customdata[0]}</b><br>"
                          "%{customdata[1]:.1f}% with access (30 min driving)<br>"
                          "Population: %{customdata[2]:,.0f}<br>"
                          "Facilities: %{customdata[3]:,.0f}<extra></extra>",
            marker_line_width=0.8,
            marker_line_color="rgba(60,60,60,0.6)"
        )
    else:
        # Create empty figure if no data
        choropleth_fig = go.Figure()
        choropleth_fig.update_layout(
            xaxis=dict(visible=False),
            yaxis=dict(visible=False),
            annotations=[dict(text="No data available", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)]
        )
except Exception as e:
    print(f"Warning: Could not create choropleth map: {e}")
    import traceback
    traceback.print_exc()
    choropleth_fig = go.Figure()
    choropleth_fig.update_layout(
        xaxis=dict(visible=False),
        yaxis=dict(visible=False),
        annotations=[dict(text="Error loading map data", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)]
    )

# ============================================================================
# World Map - initial figure with ALL countries (clickable, hover stats)
# ============================================================================
# Build initial world map with ALL countries (so first paint shows all, not just Timor-Leste)
def _build_initial_world_figure():
    fig = go.Figure()
    fig.update_layout(
        geo=dict(
            showframe=False,
            showcoastlines=True,
            coastlinecolor="rgba(0,0,0,0.35)",
            coastlinewidth=1,
            showland=True,
            landcolor="#b7c3d0",
            showocean=True,
            oceancolor="#dfe8f2",
            projection=dict(type="natural earth", rotation=dict(lon=0, lat=0)),
            bgcolor="rgba(0,0,0,0)",
            lataxis=dict(showgrid=False),
            lonaxis=dict(showgrid=False),
        ),
        margin=dict(l=0, r=0, t=40, b=0),
        paper_bgcolor="rgba(0,0,0,0)",
        hovermode="closest",
        clickmode="event+select",
        title=dict(text="All countries", x=0.5, xanchor="center", font=dict(size=16)),
    )
    GREEN_FILL = "rgba(0, 130, 0, 0.4)"
    GREEN_LINE = "#008200"
    marker_lats, marker_lons, marker_labels, marker_customdata = [], [], [], []

    precomp_summaries = (_load_precomputed_global() or {}).get("world_summaries") or {}
    for c in _all_countries_for_world:
        acc, noacc, pct = 0.0, 0.0, 0.0
        # Use precomputed stats when available (no blob call per country)
        s = precomp_summaries.get(c) if isinstance(precomp_summaries.get(c), dict) else None
        if s:
            acc = float(s.get("pop_with_access", 0))
            noacc = float(s.get("pop_without_access", 0))
            total = acc + noacc
            pct = (100.0 * acc / total) if total > 0 else 0.0
        else:
            try:
                hp = _load_home_pockets(c)
                if hp and isinstance(hp, dict):
                    s = hp.get("summary") or {}
                    acc = float(s.get("pop_with_access", 0))
                    noacc = float(s.get("pop_without_access", 0))
                    total = acc + noacc
                    pct = (100.0 * acc / total) if total > 0 else 0.0
            except Exception:
                pass
        cd_str = [c, fmt_int(acc), fmt_int(noacc), f"{pct:.1f}"]
        admin1_df = None
        try:
            admin1_df = _load_world_map_boundary(c)
            if admin1_df is None or len(admin1_df) == 0:
                hp = _load_home_pockets(c)
                if isinstance(hp, dict) and hp.get("outline") is not None:
                    admin1_df = hp["outline"]
        except Exception:
            pass
        if admin1_df is not None and len(admin1_df) > 0 and hasattr(admin1_df, "geometry"):
            try:
                try:
                    union = admin1_df.geometry.union_all() if hasattr(admin1_df.geometry, "union_all") else admin1_df.unary_union
                except Exception:
                    union = admin1_df.unary_union
                if union is not None and not union.is_empty:
                    geoms = list(union.geoms) if isinstance(union, MultiPolygon) else [union]
                    for poly in geoms:
                        if isinstance(poly, Polygon) and not poly.is_empty and poly.exterior:
                            xs = [float(x) for x, _ in poly.exterior.coords]
                            ys = [float(y) for _, y in poly.exterior.coords]
                            customdata = [cd_str] * len(xs)
                            fig.add_trace(go.Scattergeo(
                                lon=xs, lat=ys,
                                mode="lines",
                                line=dict(color=GREEN_LINE, width=2),
                                fill="toself",
                                fillcolor=GREEN_FILL,
                                customdata=customdata,
                                hovertemplate=(
                                    "<b>%{customdata[0]}</b><br>"
                                    "Population with access: %{customdata[1]}<br>"
                                    "Population without access: %{customdata[2]}<br>"
                                    "Accessibility: %{customdata[3]}%<br>"
                                    "<i>Click to view country</i><extra></extra>"
                                ),
                                name=c,
                                showlegend=False,
                            ))
            except Exception:
                try:
                    minx, miny, maxx, maxy = admin1_df.total_bounds
                    marker_lons.append(float((minx + maxx) / 2.0))
                    marker_lats.append(float((miny + maxy) / 2.0))
                    marker_labels.append(c)
                    marker_customdata.append(cd_str)
                except Exception:
                    pass
        else:
            try:
                hp = _load_home_pockets(c)
                gdf = (hp.get("outline") if isinstance(hp, dict) else None)
                if gdf is not None and len(gdf) > 0 and hasattr(gdf, "geometry"):
                    union = gdf.geometry.unary_union if hasattr(gdf.geometry, "unary_union") else gdf.unary_union
                    if union is not None and not union.is_empty:
                        geoms = list(union.geoms) if isinstance(union, MultiPolygon) else [union]
                        for poly in geoms:
                            if isinstance(poly, Polygon) and not poly.is_empty and poly.exterior:
                                xs = [float(x) for x, _ in poly.exterior.coords]
                                ys = [float(y) for _, y in poly.exterior.coords]
                                customdata = [cd_str] * len(xs)
                                fig.add_trace(go.Scattergeo(
                                    lon=xs, lat=ys, mode="lines",
                                    line=dict(color=GREEN_LINE, width=2), fill="toself", fillcolor=GREEN_FILL,
                                    customdata=customdata,
                                    hovertemplate=(
                                        "<b>%{customdata[0]}</b><br>"
                                        "Population with access: %{customdata[1]}<br>"
                                        "Population without access: %{customdata[2]}<br>"
                                        "Accessibility: %{customdata[3]}%<br>"
                                        "<i>Click to view country</i><extra></extra>"
                                    ), name=c, showlegend=False,
                                ))
                    else:
                        centroid = gdf.geometry.unary_union.centroid if hasattr(gdf.geometry, "unary_union") else gdf.unary_union.centroid
                        marker_lats.append(float(centroid.y))
                        marker_lons.append(float(centroid.x))
                        marker_labels.append(c)
                        marker_customdata.append(cd_str)
                else:
                    raise ValueError("empty")
            except Exception:
                pass
    if marker_lats and marker_lons:
        fig.add_trace(go.Scattergeo(
            lon=marker_lons, lat=marker_lats,
            mode="markers",
            marker=dict(size=12, color=GREEN_LINE, symbol="circle", line=dict(width=2, color="white")),
            text=marker_labels,
            customdata=marker_customdata,
            hovertemplate=(
                "<b>%{text}</b><br>"
                "Population with access: %{customdata[1]}<br>"
                "Population without access: %{customdata[2]}<br>"
                "Accessibility: %{customdata[3]}%<br>"
                "<i>Click to view country</i><extra></extra>"
            ),
            name="",
            showlegend=False,
        ))
    return fig


# On Azure (SKIP_HEAVY_STARTUP=1) use a light placeholder so the app starts within container timeout
if _SKIP_HEAVY_STARTUP:
    world_fig = go.Figure()
    world_fig.update_layout(
        geo=dict(
            showframe=False, showcoastlines=True, coastlinecolor="rgba(0,0,0,0.35)",
            showland=True, landcolor="#b7c3d0", showocean=True, oceancolor="#dfe8f2",
            projection=dict(type="natural earth"), bgcolor="rgba(0,0,0,0)",
        ),
        margin=dict(l=0, r=0, t=40, b=0), paper_bgcolor="rgba(0,0,0,0)",
        title=dict(text="World map (loading…)", x=0.5, xanchor="center"),
        hovermode="closest", clickmode="event+select",
    )
else:
    try:
        world_fig = _build_initial_world_figure()
    except Exception as e:
        print(f"Warning: Could not build initial world figure: {e}")
        world_fig = go.Figure()
        world_fig.update_layout(
            geo=dict(
                showframe=False, showcoastlines=True, coastlinecolor="rgba(0,0,0,0.35)",
                showland=True, landcolor="#b7c3d0", showocean=True, oceancolor="#dfe8f2",
                projection=dict(type="natural earth"), bgcolor="rgba(0,0,0,0)",
            ),
            margin=dict(l=0, r=0, t=40, b=0), paper_bgcolor="rgba(0,0,0,0)",
            title=dict(text="World map (loading…)", x=0.5, xanchor="center"),
        )

# ============================================================================
# PyDeck Functions
# ============================================================================
# Province bounds cache
_PROV_BOUNDS = {}

# PyDeck HTML cache
_DECK_HTML_CACHE = {}
_DECK_HTML_CACHE_ORDER = []
_DECK_HTML_CACHE_MAX = 32

def _cache_get(key):
    return _DECK_HTML_CACHE.get(key)

def _cache_set(key, value):
    if key in _DECK_HTML_CACHE:
        _DECK_HTML_CACHE[key] = value
        return
    _DECK_HTML_CACHE[key] = value
    _DECK_HTML_CACHE_ORDER.append(key)
    if len(_DECK_HTML_CACHE_ORDER) > _DECK_HTML_CACHE_MAX:
        old = _DECK_HTML_CACHE_ORDER.pop(0)
        _DECK_HTML_CACHE.pop(old, None)

def _proposed_key(proposed_points):
    if not proposed_points:
        return None
    out = []
    for lon, lat in proposed_points:
        try:
            out.append((round(float(lon), 5), round(float(lat), 5)))
        except Exception:
            continue
    return tuple(out) if out else None

def _trim_for_pydeck(df: pd.DataFrame, keep_cols):
    drop_cols = [c for c in ["geometry", "cachment_area", "catchment_area"] if c in df.columns]
    if drop_cols:
        df = df.drop(columns=drop_cols)
    keep = [c for c in keep_cols if c in df.columns]
    return df[keep].to_dict("records")

def _filter_pop_by_threshold(df: pd.DataFrame, *, mode: str, time_sec: int | None, dist_km: int | None) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return df
    is_walking = str(mode).lower() == "walking"
    prof_mask = (df["profile"] == ("walking" if is_walking else "driving"))
    if is_walking:
        if time_sec is None:
            return df[prof_mask].copy()
        allowed = {float(time_sec), float(time_sec) / 60.0}
        return df[prof_mask & (df["range_type"] == "time") & (df["range_value"].isin(allowed))].copy()
    if dist_km is not None:
        return df[prof_mask & (df["range_type"] == "distance") & (df["range_value"] == float(dist_km))].copy()
    if time_sec is not None:
        allowed = {float(time_sec), float(time_sec) / 60.0}
        return df[prof_mask & (df["range_type"] == "time") & (df["range_value"].isin(allowed))].copy()
    return df[prof_mask].copy()

def generate_province_deck(
    province_name,
    boundary_gdf,
    *,
    mode="driving",
    time_sec=None,
    dist_km=None,
    proposed_points=None,
    current_fac_data=None,
    pop_all_data=None,
    country: str | None = None,
):
    try:
        prov = str(province_name).strip()
        country = country or _country_name
        
        # Check cache first
        mode_l = str(mode).lower()
        t_key = int(time_sec) if time_sec is not None else None
        d_key = int(dist_km) if dist_km is not None else None
        p_key = _proposed_key(proposed_points)
        cache_key = (country, prov, mode_l, t_key, d_key, p_key)
        
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
        
        # Get bounds from cache or compute
        bounds = _PROV_BOUNDS.get((country, prov))
        if not bounds:
            selected = boundary_gdf[boundary_gdf["province"] == prov]
            if selected is None or selected.empty:
                return f"<html><body style='background:{WHITE_BG};color:{INK};font-family:system-ui;padding:16px'>No geometry for <b>{prov}</b>.</body></html>"
            min_lon, min_lat, max_lon, max_lat = selected.iloc[0].geometry.bounds
            mid_lat = float((min_lat + max_lat) / 2.0) if pd.notna(min_lat) and pd.notna(max_lat) else -8.8
            mid_lon = float((min_lon + max_lon) / 2.0) if pd.notna(min_lon) and pd.notna(max_lon) else 125.8
            # Cache bounds
            _PROV_BOUNDS[(country, prov)] = (min_lon, min_lat, max_lon, max_lat, mid_lon, mid_lat)
        else:
            min_lon, min_lat, max_lon, max_lat, mid_lon, mid_lat = bounds

        pocket_pop = _load_province_pop_pocket(prov, country=country)
        if pop_all_data is None:
            pop_all_data = pop_all
        pop_all_data = pocket_pop if pocket_pop is not None else pop_all_data
        if current_fac_data is None:
            current_fac_data = current_fac

        # Ensure lon/lat columns exist for facilities and population
        if "lon" not in current_fac_data.columns or "lat" not in current_fac_data.columns:
            if len(current_fac_data) > 0 and hasattr(current_fac_data, "geometry"):
                current_fac_data = current_fac_data.copy()
                current_fac_data["lon"] = pd.to_numeric(current_fac_data.geometry.x, errors="coerce")
                current_fac_data["lat"] = pd.to_numeric(current_fac_data.geometry.y, errors="coerce")
                current_fac_data.dropna(subset=["lon", "lat"], inplace=True)

        if "lon" not in pop_all_data.columns or "lat" not in pop_all_data.columns:
            if len(pop_all_data) > 0 and hasattr(pop_all_data, "geometry"):
                pop_all_data = pop_all_data.copy()
                pop_all_data["lon"] = pd.to_numeric(pop_all_data.geometry.x, errors="coerce")
                pop_all_data["lat"] = pd.to_numeric(pop_all_data.geometry.y, errors="coerce")
                pop_all_data.dropna(subset=["lon", "lat"], inplace=True)
        
        pop_filtered = _filter_pop_by_threshold(pop_all_data, mode=mode_l, time_sec=t_key, dist_km=d_key)
        if pop_filtered is None or len(pop_filtered) == 0:
            pop_subset = pd.DataFrame(columns=["lon", "lat", "color"])
        else:
            pop_subset = pop_filtered.loc[
                pop_filtered["lon"].between(min_lon, max_lon) & pop_filtered["lat"].between(min_lat, max_lat)
            ]
        
        current_subset = current_fac_data.loc[
            current_fac_data["lon"].between(min_lon, max_lon) & current_fac_data["lat"].between(min_lat, max_lat)
        ]
        if hasattr(current_subset, "geometry") and not current_subset.empty:
            try:
                boundary_geom = boundary_gdf.loc[boundary_gdf["province"] == prov].geometry.unary_union
                current_subset = current_subset[current_subset.geometry.within(boundary_geom)]
            except Exception:
                pass
        
        if "name" in current_subset.columns:
            cs = current_subset["name"].fillna("").astype(str)
            current_subset = current_subset.copy()
            current_subset["name"] = np.where(cs.str.strip().eq(""), "Existing Facility", cs)
        else:
            current_subset = current_subset.assign(name="Existing Facility")

        # Get icon data (lazy loaded)
        icon_data_dict = get_icon_data()

        # Ensure icon data is present for current facilities
        current_subset = current_subset.copy()
        pop_records = _trim_for_pydeck(pop_subset, ["lon", "lat", "color"])
        current_records = _trim_for_pydeck(current_subset, ["lon", "lat", "name"])
        if current_records:
            for rec in current_records:
                rec["icon_data"] = icon_data_dict["current"]
                rec["size"] = 32
        
        proposed_records = []
        if proposed_points:
            for i, (lon, lat) in enumerate(proposed_points, start=1):
                try:
                    lonf = float(lon)
                    latf = float(lat)
                except Exception:
                    continue
                if (min_lon <= lonf <= max_lon) and (min_lat <= latf <= max_lat):
                    proposed_records.append({
                        "lon": lonf, "lat": latf,
                        "name": f"Proposed Site {i}",
                        "icon_data": icon_data_dict["proposed"],
                        "size": 36,
                    })

        tile_osm = pdk.Layer(
            "TileLayer",
            data="https://c.tile.openstreetmap.org/{z}/{x}/{y}.png",
            min_zoom=0, max_zoom=19, tile_size=256,
            opacity=1.0, pickable=False
        )

        dots = pdk.Layer(
            "ScatterplotLayer",
            data=pop_records,
            get_position='[lon, lat]',
            get_radius=60, get_fill_color="color",
            opacity=0.7, pickable=False
        )

        facilities_existing = pdk.Layer(
            "IconLayer",
            data=current_records,
            get_icon="icon_data",
            get_position='[lon, lat]',
            size_scale=1.0, get_size="size",
            pickable=True
        )


        # Province boundary layer
        boundary_geojson = json.loads(boundary_gdf.to_json())
        boundary_layer = pdk.Layer(
            "GeoJsonLayer",
            data=boundary_geojson,
            stroked=True,
            filled=False,
            line_width_min_pixels=2,
            get_line_color=[0, 0, 0, 160],
        )

        layers = [tile_osm, boundary_layer, dots, facilities_existing]

        if proposed_records:
            facilities_proposed = pdk.Layer(
                "IconLayer",
                data=proposed_records,
                get_icon="icon_data",
                get_position='[lon, lat]',
                size_scale=1.0, get_size="size",
                pickable=True
            )
            layers.append(facilities_proposed)

        deck = pdk.Deck(
            layers=layers,
            views=[pdk.View("MapView", controller=True)],
            initial_view_state=pdk.ViewState(latitude=mid_lat, longitude=mid_lon, zoom=8),
            map_provider="carto",
            map_style="light",
            width="100%",
            height=860,
            parameters={"clearColor": [0.98, 0.98, 0.98, 1.0]},
            tooltip={"text": "{name}", "style": {"color": "#0c0a09"}},
        )

        deck_html = deck.to_html(as_string=True, offline=False)
        # Ensure mapbox-gl css is present
        if "</head>" in deck_html:
            deck_html = deck_html.replace(
                "</head>",
                '<link rel="stylesheet" href="/assets/css/mapbox-gl.css" />\n</head>'
            )

        proposed_row = f"""
          <div style="display:flex; align-items:center; gap:10px; margin:6px 0%;">
            <img src="{icon_data_dict['proposed']['url']}" width="16" height="16" alt="proposed">
            <span>Proposed Facility</span>
          </div>
        """

        legend_html = f"""
        <div style="
            position:absolute; right:16px; bottom:16px; z-index:9999;
            background:#ffffff; color:#0c0a09; padding:10px 12px;
            border-radius:10px; font: 13px/1.4 system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
            border:1px solid rgba(0,0,0,0.15); box-shadow:0 2px 10px rgba(0,0,0,0.18);
            min-width:180px;">
          <div style="font-weight:800; margin-bottom:6px;">Legend</div>
          <div style="display:flex; align-items:center; gap:10px; margin:6px 0;">
            <span style="display:inline-block;width:12px;height:12px;background:#00C800;border-radius:50%;"></span>
            <span>Pop. with Access</span>
          </div>
          <div style="display:flex; align-items:center; gap:10px; margin:6px 0;">
            <span style="display:inline-block;width:12px;height:12px;background:#FF0000;border-radius:50%;"></span>
            <span>Pop. without Access</span>
          </div>
          <div style="display:flex; align-items:center; gap:10px; margin:6px 0%;">
            <img src="{icon_data_dict['current']['url']}" width="16" height="16" alt="current">
            <span>Existing Facility</span>
          </div>
          {proposed_row}
        </div>
        """
        out_html = deck_html.replace("</body>", legend_html + "\n</body>")
        _cache_set(cache_key, out_html)
        return out_html

    except Exception as e:
        return f"""
        <html><body style='background:{WHITE_BG}; color:{INK}; font-family:system-ui; padding:16px'>
          <h3 style='margin:0 0 8px'>PyDeck render error</h3>
          <div style='opacity:.85'>Province: <b>{province_name}</b></div>
          <pre style='white-space:pre-wrap; font-size:12px; line-height:1.35; margin-top:12px;
                      background:#1e2620; padding:12px; border-radius:8px; border:1px solid #425040'>
{str(e)}
          </pre>
        </body></html>
        """

# Import UI components and callbacks
from .ui_components import create_layout
from .callbacks import register_callbacks


def ensure_data_loaded(country: str | None = None, require_full_data: bool = False):
    global province_summary, choropleth_gdf, province_mode_threshold_stats
    country = country or _country_name
    if country in _COUNTRY_DATA_CACHE:
        return _COUNTRY_DATA_CACHE[country]
    if SKIP_POP_ALL and country == _country_name:
        _summary = _load_summary_pockets(country)
        # Use this country's blob summary for returned data (do not use globals; they may be from another country or stale)
        ps = _summary.get("province_summary") if isinstance(_summary, dict) else None
        choro = _summary.get("choropleth_gdf") if isinstance(_summary, dict) else None
        pmts = _summary.get("province_mode_threshold_stats") if isinstance(_summary, dict) else None
        if province_summary is None or len(province_summary) == 0:
            province_summary = ps or province_summary
        if choropleth_gdf is None or len(choropleth_gdf) == 0:
            choropleth_gdf = choro or choropleth_gdf
        if province_mode_threshold_stats is None or len(province_mode_threshold_stats) == 0:
            province_mode_threshold_stats = pmts or province_mode_threshold_stats
        # Prefer blob summary for this country
        use_ps = ps if (ps is not None and len(ps) > 0) else province_summary
        use_choro = choro if (choro is not None and len(choro) > 0) else choropleth_gdf
        use_pmts = pmts if (pmts is not None and len(pmts) > 0) else province_mode_threshold_stats
        # Compute country stats from this country's blob data only
        nat_access = _nat_access
        nat_noaccess = _nat_noaccess
        nat_fac = _nat_fac
        tl_access_pct = _tl_access_pct
        if isinstance(use_ps, pd.DataFrame) and len(use_ps) > 0:
            try:
                nat_access = float(pd.to_numeric(use_ps.get("pop_with_access", pd.Series([0])), errors="coerce").sum())
                nat_noaccess = float(pd.to_numeric(use_ps.get("pop_without_access", pd.Series([0])), errors="coerce").sum())
                nat_fac = int(pd.to_numeric(use_ps.get("facility_count", pd.Series([0])), errors="coerce").sum())
                total = nat_access + nat_noaccess
                tl_access_pct = (100.0 * nat_access / total) if total > 0 else 0.0
            except Exception:
                pass
        else:
            hp = _load_home_pockets(country)
            if isinstance(hp, dict):
                s = hp.get("summary") or {}
                try:
                    nat_access, nat_noaccess, nat_fac = _summary_values(s)
                    total = nat_access + nat_noaccess
                    tl_access_pct = float(s.get("access_pct", 0)) if total <= 0 else (100.0 * nat_access / total if total > 0 else 0.0)
                except Exception:
                    pass
        if nat_access + nat_noaccess <= 0:
            try:
                ca, cn, cf, cp = get_country_aggregate_stats(country)
                if ca + cn > 0:
                    nat_access, nat_noaccess = ca, cn
                    nat_fac = max(int(nat_fac or 0), int(cf or 0))
                    tl_access_pct = cp
            except Exception:
                pass
        data = {
            "admin1": admin1,
            "current_fac": current_fac,
            "access_gdf": access_gdf,
            "no_access_gdf": no_access_gdf,
            "pop_all": pop_all,
            "province_summary": use_ps if use_ps is not None else province_summary,
            "choropleth_gdf": use_choro if use_choro is not None else choropleth_gdf,
            "pareto_df": pareto_df,
            "province_mode_threshold_stats": use_pmts if use_pmts is not None else province_mode_threshold_stats,
            "home_pockets": _load_home_pockets(country),
            "_cached_stats": {
                "nat_access": nat_access,
                "nat_noaccess": nat_noaccess,
                "nat_fac": nat_fac,
                "tl_access_pct": tl_access_pct,
            },
        }
    else:
        data = _load_country_data(country)
    _COUNTRY_DATA_CACHE[country] = data
    return data


# Initial home search: all countries (provinces filled by callback)
_initial_home_search_options = [{"label": f"{c} — All provinces", "value": f"{c}::all"} for c in _all_countries_for_world]
if not _initial_home_search_options:
    _initial_home_search_options = [{"label": f"{_country_name} — All provinces", "value": f"{_country_name}::all"}]

# Default country must be in options (for dropdown value)
_default_country = _country_name if _country_name in (COUNTRY_OPTIONS or []) else (
    (COUNTRY_OPTIONS or [_country_name])[0]
)

try:
    app.layout = create_layout(
        ASSETS, WHITE_BG, INK, GREEN_PRIMARY, GREEN_SECONDARY, GREEN_200,
        _world_nat_access, _world_nat_noaccess, _world_tl_access_pct, _world_nat_fac,
        _country_name, admin1, world_fig, choropleth_fig, province_summary, choropleth_gdf,
        COUNTRY_OPTIONS or [_country_name], _default_country,
        initial_home_search_options=_initial_home_search_options,
    )
    # Register callbacks - provide current data snapshot
    # list_countries_fresh: bypass cache so world map always shows all countries in blob
    register_callbacks(
        app, admin1, current_fac, pop_all, province_summary, pareto_df,
        choropleth_gdf, _nat_access, _nat_noaccess, _tl_access_pct, _nat_fac,
        _country_name, generate_province_deck, ensure_data_loaded,
        _load_home_pockets, _load_pareto_pocket, _load_latest_optimization_points,
        list_available_countries,
        list_countries_fresh=lambda: list_available_countries(refresh_seconds=0),
        load_world_map_boundary=_load_world_map_boundary,
        load_world_summary_only=_load_world_summary_only,
        load_province_names_only=_load_province_names_only,
        get_precomputed_world_summaries=lambda: (_load_precomputed_global() or {}).get("world_summaries"),
        get_cached_world_stats=get_cached_world_stats,
        get_summary_values=_summary_values,
        get_country_aggregate_stats=get_country_aggregate_stats,
        country_centers=COUNTRY_CENTERS,
    )
except Exception as e:
    import traceback
    traceback.print_exc()
    print(f"ERROR: Layout/callbacks failed: {e}. Serving minimal error page.")
    app.layout = html.Div([
        html.H1("Application load error", style={"color": INK, "fontFamily": "system-ui"}),
        html.P(f"The page could not load: {e}", style={"marginTop": 12}),
        html.P("Check the terminal or server logs for details.", style={"marginTop": 8}),
    ], style={"padding": 24, "maxWidth": 600, "margin": "40px auto"})

# ============================================================================
# Run App
# ============================================================================
if __name__ == "__main__":
    print(f"Starting server on port {PORT}...")
    app.run(debug=False, host="0.0.0.0", port=PORT)
