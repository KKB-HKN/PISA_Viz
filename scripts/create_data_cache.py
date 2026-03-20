"""
Script to create and upload data cache to Azure Blob Storage for Timor-Leste
This pre-computes aggregated statistics and saves them to blob storage for faster loading
"""
from pathlib import Path
import sys
_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import os
import pickle
import json
import hashlib
from datetime import datetime
import pandas as pd
import geopandas as gpd

from vizdash.data_loader import load_all_data
from vizdash.data_cache import compute_aggregated_stats, get_cache_key, CACHE_VERSION
from vizdash.azure_config import (
    get_blob_service_client,
    AZURE_STORAGE_ACCOUNT_NAME,
    AZURE_STORAGE_ACCOUNT_KEY,
    AZURE_BLOB_BOUNDARIES,
    AZURE_BLOB_FACILITIES,
    AZURE_BLOB_POPULATION,
    AZURE_BLOB_OPTIMIZATION,
    USE_AZURE_BLOB
)

# Cache container name (store cache in a dedicated container or use boundaries-data)
CACHE_CONTAINER = "boundaries-data"  # Store cache alongside boundaries data
CACHE_BLOB_PREFIX = "Timor-Leste/cache/"

def upload_cache_to_blob(cache_key: str, cache_data: dict, aggregated_stats: dict):
    """Upload cache files to Azure Blob Storage"""
    if not USE_AZURE_BLOB:
        print("Azure Blob Storage not configured, skipping upload")
        return False
    
    try:
        blob_service_client = get_blob_service_client()
        container_client = blob_service_client.get_container_client(CACHE_CONTAINER)
        
        # Ensure container exists
        try:
            container_client.create_container()
            print(f"Created container: {CACHE_CONTAINER}")
        except Exception:
            pass  # Container already exists
        
        # Prepare cache data for upload
        cache_payload = {
            "province_summary": cache_data.get("province_summary"),
            "pareto_df": cache_data.get("pareto_df"),
            "aggregated_stats": aggregated_stats,
            "admin1_provinces": list(cache_data.get("admin1", gpd.GeoDataFrame()).get("province", [])) if len(cache_data.get("admin1", gpd.GeoDataFrame())) > 0 else [],
            "facility_count": len(cache_data.get("current_fac", gpd.GeoDataFrame())),
        }
        
        # Serialize cache data
        cache_bytes = pickle.dumps(cache_payload)
        
        # Upload cache file
        cache_blob_name = f"{CACHE_BLOB_PREFIX}cache_{cache_key}.pkl"
        cache_blob_client = container_client.get_blob_client(cache_blob_name)
        cache_blob_client.upload_blob(cache_bytes, overwrite=True)
        print(f"Uploaded cache file: {cache_blob_name} ({len(cache_bytes)} bytes)")
        
        # Upload metadata
        metadata = {
            "created": datetime.now().isoformat(),
            "cache_key": cache_key,
            "version": CACHE_VERSION,
            "aggregated_stats": aggregated_stats  # Include stats in metadata for quick access
        }
        metadata_bytes = json.dumps(metadata, indent=2).encode('utf-8')
        metadata_blob_name = f"{CACHE_BLOB_PREFIX}cache_{cache_key}.meta"
        metadata_blob_client = container_client.get_blob_client(metadata_blob_name)
        metadata_blob_client.upload_blob(metadata_bytes, overwrite=True)
        print(f"Uploaded metadata file: {metadata_blob_name} ({len(metadata_bytes)} bytes)")
        
        # Upload cache index (for easy lookup)
        index = {
            "latest_cache_key": cache_key,
            "cache_version": CACHE_VERSION,
            "created": datetime.now().isoformat(),
            "cache_files": {
                "data": cache_blob_name,
                "metadata": metadata_blob_name
            }
        }
        index_bytes = json.dumps(index, indent=2).encode('utf-8')
        index_blob_name = f"{CACHE_BLOB_PREFIX}index.json"
        index_blob_client = container_client.get_blob_client(index_blob_name)
        index_blob_client.upload_blob(index_bytes, overwrite=True)
        print(f"Uploaded cache index: {index_blob_name}")
        
        return True
    except Exception as e:
        print(f"Error uploading cache to blob: {e}")
        import traceback
        traceback.print_exc()
        return False

def main():
    """Main function to create and upload data cache"""
    print("=" * 60)
    print("Creating Data Cache for Timor-Leste")
    print("=" * 60)
    
    if not USE_AZURE_BLOB:
        print("ERROR: Azure Blob Storage not configured!")
        print("Please set AZURE_STORAGE_ACCOUNT_NAME and AZURE_STORAGE_ACCOUNT_KEY")
        return 1
    
    print(f"\nStorage Account: {AZURE_STORAGE_ACCOUNT_NAME}")
    print(f"Cache Container: {CACHE_CONTAINER}")
    print(f"Cache Prefix: {CACHE_BLOB_PREFIX}")
    print()
    
    # Load all data
    print("Step 1: Loading all data files...")
    try:
        data = load_all_data()
        print(f"[OK] Data loaded successfully")
        print(f"  - Admin1 boundaries: {len(data.get('admin1', gpd.GeoDataFrame()))}")
        print(f"  - Facilities: {len(data.get('current_fac', gpd.GeoDataFrame()))}")
        print(f"  - Population (access): {len(data.get('access_gdf', gpd.GeoDataFrame()))}")
        print(f"  - Population (no access): {len(data.get('no_access_gdf', gpd.GeoDataFrame()))}")
        print(f"  - Province summary: {len(data.get('province_summary', pd.DataFrame()))}")
        print(f"  - Pareto data: {len(data.get('pareto_df', pd.DataFrame()))}")
    except Exception as e:
        print(f"[ERROR] Error loading data: {e}")
        import traceback
        traceback.print_exc()
        return 1
    
    # Compute aggregated statistics
    print("\nStep 2: Computing aggregated statistics...")
    try:
        aggregated_stats = compute_aggregated_stats(data)
        print(f"[OK] Statistics computed")
        print(f"  - National access: {aggregated_stats.get('nat_access', 0):,.0f}")
        print(f"  - National no access: {aggregated_stats.get('nat_noaccess', 0):,.0f}")
        print(f"  - Total facilities: {aggregated_stats.get('nat_fac', 0)}")
        print(f"  - Access percentage: {aggregated_stats.get('tl_access_pct', 0):.2f}%")
        print(f"  - Provinces: {len(aggregated_stats.get('province_stats', {}))}")
    except Exception as e:
        print(f"[ERROR] Error computing statistics: {e}")
        import traceback
        traceback.print_exc()
        return 1
    
    # Generate cache key
    print("\nStep 3: Generating cache key...")
    try:
        cache_key = get_cache_key()
        print(f"[OK] Cache key: {cache_key[:16]}...")
    except Exception as e:
        print(f"[ERROR] Error generating cache key: {e}")
        return 1
    
    # Upload cache to blob storage
    print("\nStep 4: Uploading cache to Azure Blob Storage...")
    try:
        success = upload_cache_to_blob(cache_key, data, aggregated_stats)
        if success:
            print(f"[OK] Cache uploaded successfully!")
        else:
            print(f"[ERROR] Failed to upload cache")
            return 1
    except Exception as e:
        print(f"✗ Error uploading cache: {e}")
        import traceback
        traceback.print_exc()
        return 1
    
    print("\n" + "=" * 60)
    print("Cache creation complete!")
    print("=" * 60)
    print(f"\nCache Key: {cache_key}")
    print(f"Cache Location: {CACHE_CONTAINER}/{CACHE_BLOB_PREFIX}")
    print(f"\nThe application will now use this cache for faster data loading.")
    
    return 0

if __name__ == "__main__":
    exit(main())

