"""
Data Caching Module - Handles caching of processed data and pre-aggregated statistics
"""
import os
import pickle
import hashlib
import json
from pathlib import Path
from datetime import datetime, timedelta
import pandas as pd
import geopandas as gpd

try:
    from .azure_config import (
        AZURE_STORAGE_CONTAINER_DATA,
        get_blob_service_client,
        read_blob_as_bytes,
        blob_exists,
        USE_AZURE_BLOB
    )
    # Try to import AZURE_BLOB_BOUNDARIES if available
    try:
        from .azure_config import AZURE_BLOB_BOUNDARIES
    except ImportError:
        AZURE_BLOB_BOUNDARIES = "boundaries-data"
except Exception:
    USE_AZURE_BLOB = False
    AZURE_BLOB_BOUNDARIES = "boundaries-data"

# Cache configuration
# Use /home for Azure App Service (persistent) or /tmp for local
if os.path.exists("/home"):
    CACHE_DIR = Path("/home/data_cache")
elif os.path.exists("/tmp"):
    CACHE_DIR = Path("/tmp/data_cache")
else:
    CACHE_DIR = Path("./data_cache")

try:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
except Exception as e:
    print(f"Warning: Could not create cache directory {CACHE_DIR}: {e}")
    # Fallback to current directory
    CACHE_DIR = Path("./data_cache")
    CACHE_DIR.mkdir(exist_ok=True)

CACHE_EXPIRY_HOURS = 24  # Cache expires after 24 hours
CACHE_VERSION = "1.0"  # Increment to invalidate old caches

# Data file hashes for cache invalidation
DATA_FILES = [
    "Timor-Leste_geo_boundaries_admin.geojson",
    "Timor-Leste_pop_with_access.geojson",
    "Timor-Leste_pop_without_access.geojson",
    "Timor-Leste_current_hospitals.geojson",
    "facility_coverage_with_locations.csv"
]


def get_file_hash(container_name: str, blob_name: str) -> str:
    """Get hash of a blob file for cache invalidation"""
    if not USE_AZURE_BLOB:
        local_path = Path(blob_name)
        if local_path.exists():
            with open(local_path, "rb") as f:
                return hashlib.md5(f.read()).hexdigest()
        return ""
    
    try:
        blob_client = get_blob_service_client().get_blob_client(
            container=container_name, blob=blob_name
        )
        props = blob_client.get_blob_properties()
        # Use last modified time and size as hash
        return hashlib.md5(
            f"{props.last_modified}_{props.size}".encode()
        ).hexdigest()
    except Exception:
        return ""


def get_cache_key() -> str:
    """Generate cache key based on data file hashes"""
    hashes = []
    for filename in DATA_FILES:
        if USE_AZURE_BLOB:
            # Try to get hash from the correct container
            from .azure_config import (
                AZURE_BLOB_BOUNDARIES,
                AZURE_BLOB_FACILITIES,
                AZURE_BLOB_POPULATION,
                AZURE_BLOB_OPTIMIZATION,
            )
            
            # Determine container based on filename
            filename_lower = filename.lower()
            if "boundaries" in filename_lower or "admin" in filename_lower:
                container = AZURE_BLOB_BOUNDARIES
            elif "facilities" in filename_lower or "hospitals" in filename_lower or "current" in filename_lower:
                container = AZURE_BLOB_FACILITIES
            elif "population" in filename_lower or "pop_with" in filename_lower:
                container = AZURE_BLOB_POPULATION
            elif "coverage" in filename_lower or "pareto" in filename_lower:
                container = AZURE_BLOB_OPTIMIZATION
            else:
                container = AZURE_STORAGE_CONTAINER_DATA
            
            # Try with Timor-Leste/ prefix first, then without
            hash_val = get_file_hash(container, f"Timor-Leste/{filename}")
            if not hash_val:
                hash_val = get_file_hash(container, filename)
        else:
            hash_val = get_file_hash("", filename)
        hashes.append(f"{filename}:{hash_val}")
    
    cache_string = f"{CACHE_VERSION}:{':'.join(hashes)}"
    return hashlib.md5(cache_string.encode()).hexdigest()


def get_cache_path(cache_key: str) -> Path:
    """Get path to cache file"""
    return CACHE_DIR / f"cache_{cache_key}.pkl"


def get_metadata_path(cache_key: str) -> Path:
    """Get path to cache metadata file"""
    return CACHE_DIR / f"cache_{cache_key}.meta"


def is_cache_valid(cache_key: str) -> bool:
    """Check if cache is valid and not expired"""
    cache_path = get_cache_path(cache_key)
    metadata_path = get_metadata_path(cache_key)
    
    if not cache_path.exists() or not metadata_path.exists():
        return False
    
    try:
        with open(metadata_path, "r") as f:
            metadata = json.load(f)
        
        # Check expiry
        created_time = datetime.fromisoformat(metadata["created"])
        if datetime.now() - created_time > timedelta(hours=CACHE_EXPIRY_HOURS):
            return False
        
        return True
    except Exception:
        return False


def save_cache(cache_key: str, data: dict, aggregated_stats: dict):
    """Save processed data and aggregated statistics to cache"""
    try:
        cache_path = get_cache_path(cache_key)
        metadata_path = get_metadata_path(cache_key)
        
        # Save data (excluding geometry-heavy dataframes for now, or use compression)
        cache_data = {
            "province_summary": data.get("province_summary"),
            "pareto_df": data.get("pareto_df"),
            "aggregated_stats": aggregated_stats,
            # Store lightweight versions of GeoDataFrames (just metadata)
            "admin1_provinces": list(data.get("admin1", gpd.GeoDataFrame()).get("province", [])) if len(data.get("admin1", gpd.GeoDataFrame())) > 0 else [],
            "facility_count": len(data.get("current_fac", gpd.GeoDataFrame())),
        }
        
        with open(cache_path, "wb") as f:
            pickle.dump(cache_data, f)
        
        # Save metadata
        metadata = {
            "created": datetime.now().isoformat(),
            "cache_key": cache_key,
            "version": CACHE_VERSION
        }
        
        with open(metadata_path, "w") as f:
            json.dump(metadata, f)
        
        print(f"Cache saved: {cache_key[:8]}...")
        return True
    except Exception as e:
        print(f"Error saving cache: {e}")
        return False


def load_cache(cache_key: str):
    """Load cached data and aggregated statistics from local file or blob storage"""
    # Try loading from blob storage first (if configured)
    if USE_AZURE_BLOB:
        try:
            blob_service_client = get_blob_service_client()
            # Try boundaries-data container first (where we uploaded the cache)
            containers_to_try = [AZURE_BLOB_BOUNDARIES, AZURE_STORAGE_CONTAINER_DATA]
            for container_name in containers_to_try:
                try:
                    container_client = blob_service_client.get_container_client(container_name)
                    
                    # Try loading from blob storage
                    cache_blob_name = f"Timor-Leste/cache/cache_{cache_key}.pkl"
                    try:
                        blob_client = container_client.get_blob_client(cache_blob_name)
                        cache_bytes = blob_client.download_blob().readall()
                        cache_data = pickle.loads(cache_bytes)
                        print(f"Cache loaded from blob storage ({container_name}): {cache_key[:8]}...")
                        return cache_data.get("aggregated_stats", {}), cache_data
                    except Exception:
                        # Try alternative path
                        cache_blob_name_alt = f"cache/cache_{cache_key}.pkl"
                        try:
                            blob_client = container_client.get_blob_client(cache_blob_name_alt)
                            cache_bytes = blob_client.download_blob().readall()
                            cache_data = pickle.loads(cache_bytes)
                            print(f"Cache loaded from blob storage ({container_name}, alt path): {cache_key[:8]}...")
                            return cache_data.get("aggregated_stats", {}), cache_data
                        except Exception:
                            continue
                except Exception:
                    continue
        except Exception as e:
            print(f"Warning: Could not load cache from blob: {e}")
            pass  # Fall through to local file
    
    # Fallback to local file
    try:
        cache_path = get_cache_path(cache_key)
        
        if not cache_path.exists():
            return None
        
        with open(cache_path, "rb") as f:
            cache_data = pickle.load(f)
        
        print(f"Cache loaded from local file: {cache_key[:8]}...")
        return cache_data.get("aggregated_stats", {}), cache_data
    except Exception as e:
        print(f"Error loading cache: {e}")
        return None


def compute_aggregated_stats(data: dict) -> dict:
    """Pre-compute aggregated statistics from loaded data"""
    stats = {}
    
    try:
        province_summary = data.get("province_summary", pd.DataFrame())
        
        if len(province_summary) > 0:
            # National totals
            stats["nat_access"] = float(province_summary["pop_with_access"].sum()) if "pop_with_access" in province_summary.columns else 0.0
            stats["nat_noaccess"] = float(province_summary["pop_without_access"].sum()) if "pop_without_access" in province_summary.columns else 0.0
            stats["nat_fac"] = int(province_summary["facility_count"].sum()) if "facility_count" in province_summary.columns else 0
            stats["tl_total_pop"] = stats["nat_access"] + stats["nat_noaccess"]
            stats["tl_access_pct"] = (100.0 * stats["nat_access"] / stats["tl_total_pop"]) if stats["tl_total_pop"] > 0 else 0.0
            
            # Province-level stats (for quick lookup)
            stats["province_stats"] = {}
            for _, row in province_summary.iterrows():
                province = row.get("province", "")
                if province:
                    stats["province_stats"][province] = {
                        "pop_with_access": float(row.get("pop_with_access", 0)),
                        "pop_without_access": float(row.get("pop_without_access", 0)),
                        "total_pop": float(row.get("pop_with_access", 0) + row.get("pop_without_access", 0)),
                        "access_pct": float(row.get("access_pct", 0)),
                        "facility_count": int(row.get("facility_count", 0)),
                        "area_km2": float(row.get("area_km2", 0))
                    }
        else:
            stats["nat_access"] = 0.0
            stats["nat_noaccess"] = 0.0
            stats["nat_fac"] = 0
            stats["tl_total_pop"] = 0.0
            stats["tl_access_pct"] = 0.0
            stats["province_stats"] = {}
        
        # Data counts
        stats["admin1_count"] = len(data.get("admin1", gpd.GeoDataFrame()))
        stats["facility_count"] = len(data.get("current_fac", gpd.GeoDataFrame()))
        stats["pop_all_count"] = len(data.get("pop_all", gpd.GeoDataFrame()))
        
    except Exception as e:
        print(f"Error computing aggregated stats: {e}")
        stats = {
            "nat_access": 0.0,
            "nat_noaccess": 0.0,
            "nat_fac": 0,
            "tl_total_pop": 0.0,
            "tl_access_pct": 0.0,
            "province_stats": {},
            "admin1_count": 0,
            "facility_count": 0,
            "pop_all_count": 0
        }
    
    return stats

