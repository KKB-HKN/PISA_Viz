"""
Upload just the CSV file with improved error handling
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
import time

# Configuration
AZURE_STORAGE_ACCOUNT_NAME = os.getenv("AZURE_STORAGE_ACCOUNT_NAME", "uvapisaabwdevsa")
AZURE_STORAGE_ACCOUNT_KEY = os.getenv("AZURE_STORAGE_ACCOUNT_KEY", "")

def get_blob_service_client():
    account_url = f"https://{AZURE_STORAGE_ACCOUNT_NAME}.blob.core.windows.net"
    return BlobServiceClient(account_url=account_url, credential=AZURE_STORAGE_ACCOUNT_KEY)

def upload_csv():
    filename = "facility_coverage_with_locations.csv"
    container_name = "optimization"
    blob_path = "Timor-Leste/facility_coverage_with_locations.csv"
    
    file_path = _REPO / filename
    if not file_path.exists():
        print(f"File not found: {filename}")
        return False
    
    file_size = file_path.stat().st_size
    print(f"Uploading {filename} ({file_size:,} bytes) to {container_name}/{blob_path}...")
    
    try:
        blob_service_client = get_blob_service_client()
        blob_client = blob_service_client.get_blob_client(container=container_name, blob=blob_path)
        
        # Try with very long timeout and smaller chunks
        print("  Using chunked upload with extended timeout...")
        with open(file_path, "rb") as data:
            blob_client.upload_blob(
                data, 
                overwrite=True, 
                max_concurrency=1,  # Single connection to avoid conflicts
                timeout=900  # 15 minute timeout
            )
        
        print(f"  [OK] Successfully uploaded {filename}")
        return True
    except Exception as e:
        print(f"  [ERROR] Failed to upload: {e}")
        return False

if __name__ == "__main__":
    print("=" * 60)
    print("Uploading CSV file only")
    print("=" * 60)
    success = upload_csv()
    sys.exit(0 if success else 1)



