"""
Script to upload data files to Azure Blob Storage with correct container structure
Matches the structure expected by the application
"""
from pathlib import Path
import sys
_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import os
import sys
from pathlib import Path
from azure.storage.blob import BlobServiceClient

# Fix Windows console encoding
if sys.platform == 'win32':
    import codecs
    sys.stdout = codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict')
    sys.stderr = codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict')

# Configuration - using AccountName/AccountKey approach
AZURE_STORAGE_ACCOUNT_NAME = os.getenv("AZURE_STORAGE_ACCOUNT_NAME", "uvapisaabwdevsa")
AZURE_STORAGE_ACCOUNT_KEY = os.getenv("AZURE_STORAGE_ACCOUNT_KEY", "")

# Container mapping (matching data_loader.py)
CONTAINERS = {
    "boundaries": "boundaries-data",
    "facilities": "facilities-data",
    "population": "population-data",
    "optimization": "optimization",
    "assets": "assets"
}

# File to container mapping
FILE_MAPPING = {
    "Timor-Leste_geo_boundaries_admin.geojson": ("boundaries", "Timor-Leste/Timor-Leste_geo_boundaries_admin.geojson"),
    "Timor-Leste_current_hospitals.geojson": ("facilities", "Timor-Leste/Timor-Leste_current_hospitals.geojson"),
    "Timor-Leste_pop_with_access.geojson": ("population", "Timor-Leste/Timor-Leste_pop_with_access.geojson"),
    "Timor-Leste_pop_without_access.geojson": ("population", "Timor-Leste/Timor-Leste_pop_without_access.geojson"),
    "facility_coverage_with_locations.csv": ("optimization", "Timor-Leste/facility_coverage_with_locations.csv"),
}

# Asset files
ASSET_FILES = [
    "PISA logo.svg",
    "Company-logo.svg",
    "Dotted map.svg",
    "Docs, roads.svg",
    "Simulation icon.svg",
    "Countries Icon.svg",
    "Facilities Icon.svg",
    "Pop with access.svg",
    "location-2955.png",
    "hospital-location-pin-10718.png",
    "ABW Logo BlueGreen SVG.svg",
    "Ortec logo.png",
    "UVA logo.png",
]

def get_blob_service_client():
    """Get blob service client using AccountName/AccountKey"""
    from azure.storage.blob import BlobServiceClient
    account_url = f"https://{AZURE_STORAGE_ACCOUNT_NAME}.blob.core.windows.net"
    return BlobServiceClient(account_url=account_url, credential=AZURE_STORAGE_ACCOUNT_KEY)

def create_container_if_not_exists(blob_service_client, container_name):
    """Create container if it doesn't exist"""
    try:
        container_client = blob_service_client.get_container_client(container_name)
        if not container_client.exists():
            print(f"Creating container: {container_name}")
            blob_service_client.create_container(container_name)
            print(f"[OK] Container '{container_name}' created")
        else:
            print(f"Container '{container_name}' already exists")
    except Exception as e:
        print(f"[WARNING] Error with container {container_name}: {e}")

def upload_file(blob_service_client, container_name, local_file_path, blob_name, max_retries=3):
    """Upload a single file to blob storage with retry logic"""
    if not os.path.exists(local_file_path):
        print(f"  [SKIP] File not found: {local_file_path}")
        return False
    
    blob_client = blob_service_client.get_blob_client(container=container_name, blob=blob_name)
    
    for attempt in range(1, max_retries + 1):
        try:
            file_size = os.path.getsize(local_file_path)
            print(f"  Uploading {blob_name} to {container_name} ({file_size:,} bytes, attempt {attempt}/{max_retries})...")
            
            # Use chunked upload for large files to avoid timeouts
            if file_size > 10 * 1024 * 1024:  # Files larger than 10MB
                print(f"    Using chunked upload for large file...")
                with open(local_file_path, "rb") as data:
                    blob_client.upload_blob(data, overwrite=True, max_concurrency=2, timeout=300)
            else:
                with open(local_file_path, "rb") as data:
                    blob_client.upload_blob(data, overwrite=True, timeout=300)
            
            print(f"  [OK] Uploaded {blob_name}")
            return True
        except Exception as e:
            if attempt < max_retries:
                wait_time = attempt * 2  # Exponential backoff: 2s, 4s, 6s
                print(f"  [RETRY] Attempt {attempt} failed: {e}")
                print(f"    Retrying in {wait_time} seconds...")
                import time
                time.sleep(wait_time)
            else:
                print(f"  [ERROR] Failed after {max_retries} attempts: {e}")
                return False
    
    return False

def main():
    """Main upload function"""
    print("=" * 60)
    print("Uploading Data Files to Azure Blob Storage")
    print("=" * 60)
    print(f"\nStorage Account: {AZURE_STORAGE_ACCOUNT_NAME}")
    print()
    
    try:
        blob_service_client = get_blob_service_client()
        print("[OK] Connected to Azure Blob Storage")
    except Exception as e:
        print(f"[ERROR] Error connecting to Azure Blob Storage: {e}")
        return 1
    
    # Create all containers
    print("\nStep 1: Creating containers...")
    for container_name in CONTAINERS.values():
        create_container_if_not_exists(blob_service_client, container_name)
    
    # Upload data files
    print("\nStep 2: Uploading data files...")
    base_dir = _REPO
    success_count = 0
    for filename, (container_type, blob_path) in FILE_MAPPING.items():
        container_name = CONTAINERS[container_type]
        file_path = base_dir / filename
        if upload_file(blob_service_client, container_name, file_path, blob_path):
            success_count += 1
    
    print(f"\n[OK] Uploaded {success_count}/{len(FILE_MAPPING)} data files")
    
    # Upload asset files
    print("\nStep 3: Uploading asset files...")
    success_count = 0
    for filename in ASSET_FILES:
        container_name = CONTAINERS["assets"]
        file_path = base_dir / filename
        blob_path = filename  # Assets go directly in container root
        if upload_file(blob_service_client, container_name, file_path, blob_path):
            success_count += 1
    
    print(f"\n[OK] Uploaded {success_count}/{len(ASSET_FILES)} asset files")
    
    print("\n" + "=" * 60)
    print("Upload complete!")
    print("=" * 60)
    print("\nData files are now available in blob storage.")
    print("The application should now be able to load data and display maps.")
    
    return 0

if __name__ == "__main__":
    exit(main())

