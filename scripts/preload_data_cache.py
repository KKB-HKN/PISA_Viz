"""
Pre-load data from Azure Blob Storage to local cache for faster startup
This script downloads all data files from blob storage to a local cache directory
"""
from pathlib import Path
import sys
_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import os
import sys
from pathlib import Path
import time

try:
    from vizdash.azure_config import (
        get_blob_service_client,
        AZURE_BLOB_BOUNDARIES,
        AZURE_BLOB_FACILITIES,
        AZURE_BLOB_POPULATION,
        AZURE_BLOB_OPTIMIZATION,
        USE_AZURE_BLOB
    )
except Exception as e:
    print(f"Error importing azure_config: {e}")
    sys.exit(1)

# Local cache directory (repo-relative when not on Azure)
CACHE_DIR = Path("/home/data_cache") if os.path.exists("/home") else (_REPO / "data_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# File to container mapping
FILE_MAPPING = {
    "Timor-Leste_geo_boundaries_admin.geojson": (AZURE_BLOB_BOUNDARIES, "Timor-Leste/Timor-Leste_geo_boundaries_admin.geojson"),
    "Timor-Leste_current_hospitals.geojson": (AZURE_BLOB_FACILITIES, "Timor-Leste/Timor-Leste_current_hospitals.geojson"),
    "Timor-Leste_pop_with_access.geojson": (AZURE_BLOB_POPULATION, "Timor-Leste/Timor-Leste_pop_with_access.geojson"),
    "Timor-Leste_pop_without_access.geojson": (AZURE_BLOB_POPULATION, "Timor-Leste/Timor-Leste_pop_without_access.geojson"),
    "facility_coverage_with_locations.csv": (AZURE_BLOB_OPTIMIZATION, "Timor-Leste/facility_coverage_with_locations.csv"),
}

def download_file(blob_service_client, container_name, blob_path, local_path):
    """Download a file from blob storage to local cache"""
    try:
        blob_client = blob_service_client.get_blob_client(container=container_name, blob=blob_path)
        
        # Check if file exists and get size
        try:
            props = blob_client.get_blob_properties()
            blob_size = props.size
        except Exception:
            print(f"  [SKIP] Blob not found: {container_name}/{blob_path}")
            return False
        
        # Check if local file exists and is same size (skip if already cached)
        if local_path.exists():
            local_size = local_path.stat().st_size
            if local_size == blob_size:
                print(f"  [CACHED] {local_path.name} ({blob_size:,} bytes)")
                return True
        
        # Download file
        print(f"  [DOWNLOAD] {local_path.name} from {container_name}/{blob_path}...")
        start_time = time.time()
        with open(local_path, "wb") as f:
            download_stream = blob_client.download_blob()
            f.write(download_stream.readall())
        
        elapsed = time.time() - start_time
        print(f"  [OK] Downloaded {local_path.name} ({blob_size:,} bytes in {elapsed:.2f}s)")
        return True
    except Exception as e:
        print(f"  [ERROR] Failed to download {blob_path}: {e}")
        return False

def main():
    """Main function to pre-load data cache"""
    print("=" * 60)
    print("Pre-loading Data Cache from Azure Blob Storage")
    print("=" * 60)
    
    if not USE_AZURE_BLOB:
        print("[ERROR] Azure Blob Storage not configured!")
        return 1
    
    print(f"\nCache Directory: {CACHE_DIR}")
    print(f"Storage Account: {os.getenv('AZURE_STORAGE_ACCOUNT_NAME', 'N/A')}")
    print()
    
    try:
        blob_service_client = get_blob_service_client()
        print("[OK] Connected to Azure Blob Storage")
    except Exception as e:
        print(f"[ERROR] Failed to connect to Azure Blob Storage: {e}")
        return 1
    
    # Download all data files
    print("\nDownloading data files...")
    start_time = time.time()
    success_count = 0
    
    for filename, (container_name, blob_path) in FILE_MAPPING.items():
        local_path = CACHE_DIR / filename
        if download_file(blob_service_client, container_name, blob_path, local_path):
            success_count += 1
    
    elapsed = time.time() - start_time
    print(f"\n[OK] Downloaded {success_count}/{len(FILE_MAPPING)} files in {elapsed:.2f}s")
    print(f"\nCache directory: {CACHE_DIR}")
    print("Data files are now available locally for fast loading.")
    
    return 0 if success_count == len(FILE_MAPPING) else 1

if __name__ == "__main__":
    exit(main())



