"""
Script to upload data files and assets to Azure Blob Storage
Run this script after setting up Azure Storage Account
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

# Fix Windows console encoding for emoji characters
if sys.platform == 'win32':
    import codecs
    sys.stdout = codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict')
    sys.stderr = codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict')

# Configuration
AZURE_STORAGE_CONNECTION_STRING = os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")
CONTAINER_DATA = os.getenv("AZURE_STORAGE_CONTAINER_DATA", "data")
CONTAINER_ASSETS = os.getenv("AZURE_STORAGE_CONTAINER_ASSETS", "assets")

# Data files to upload
DATA_FILES = [
    "Timor-Leste_geo_boundaries_admin.geojson",
    "Timor-Leste_pop_with_access.geojson",
    "Timor-Leste_pop_without_access.geojson",
    "Timor-Leste_current_hospitals.geojson",
    "facility_coverage_with_locations.csv",
]

# Asset files to upload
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
]


def upload_file(blob_service_client, container_name, local_file_path, blob_name):
    """Upload a single file to blob storage"""
    try:
        blob_client = blob_service_client.get_blob_client(container=container_name, blob=blob_name)
        
        if not os.path.exists(local_file_path):
            print(f"  ⚠️  File not found: {local_file_path}")
            return False
        
        print(f"  📤 Uploading {blob_name}...")
        with open(local_file_path, "rb") as data:
            blob_client.upload_blob(data, overwrite=True)
        print(f"  ✅ Uploaded {blob_name}")
        return True
    except Exception as e:
        print(f"  ❌ Error uploading {blob_name}: {e}")
        return False


def create_container_if_not_exists(blob_service_client, container_name):
    """Create container if it doesn't exist"""
    try:
        container_client = blob_service_client.get_container_client(container_name)
        if not container_client.exists():
            print(f"Creating container: {container_name}")
            try:
                blob_service_client.create_container(container_name)
                print(f"✅ Container '{container_name}' created")
            except Exception as create_error:
                # If creation fails due to permissions, try to check if it exists via access
                error_msg = str(create_error)
                if "authorization" in error_msg.lower() or "permission" in error_msg.lower():
                    print(f"⚠️  Warning: Cannot create container due to permissions.")
                    print(f"   Error: {error_msg}")
                    print(f"   Please ask an administrator to:")
                    print(f"   1. Create the container '{container_name}' manually in Azure Portal, OR")
                    print(f"   2. Grant you 'Storage Blob Data Contributor' role on the storage account")
                    print(f"   Attempting to continue - container may already exist...")
                    # Try to access it anyway - might already exist
                    try:
                        container_client.get_container_properties()
                        print(f"✅ Container '{container_name}' exists and is accessible")
                    except Exception:
                        raise create_error
                else:
                    raise
        else:
            print(f"Container '{container_name}' already exists")
    except Exception as e:
        print(f"❌ Error with container {container_name}: {e}")
        raise


def main():
    """Main upload function"""
    if not AZURE_STORAGE_CONNECTION_STRING:
        print("❌ Error: AZURE_STORAGE_CONNECTION_STRING environment variable is not set")
        print("Please set it using:")
        print("  export AZURE_STORAGE_CONNECTION_STRING='your-connection-string'")
        print("Or in Azure App Service, add it as an Application Setting")
        print("\n💡 Tip: If you don't have access to connection strings, ask your Azure")
        print("   administrator to create the containers manually and grant you")
        print("   'Storage Blob Data Contributor' role on the storage account.")
        return
    
    try:
        blob_service_client = BlobServiceClient.from_connection_string(AZURE_STORAGE_CONNECTION_STRING)
        print("✅ Connected to Azure Blob Storage")
    except Exception as e:
        print(f"❌ Error connecting to Azure Blob Storage: {e}")
        print("\n💡 Troubleshooting:")
        print("   1. Verify the connection string is correct")
        print("   2. Check if you have access to the storage account")
        print("   3. Ensure the storage account exists in resource group 'uva-pisa-abw-dev-rg'")
        return
    
    # Create containers (with error handling for permission issues)
    print("\n📦 Creating containers...")
    try:
        create_container_if_not_exists(blob_service_client, CONTAINER_DATA)
        create_container_if_not_exists(blob_service_client, CONTAINER_ASSETS)
    except Exception as e:
        print(f"\n⚠️  Container creation had issues. If containers already exist, upload will continue.")
        print(f"   If upload fails, please create containers manually in Azure Portal.")
        response = input("\nContinue with upload? (y/n): ")
        if response.lower() != 'y':
            print("Upload cancelled.")
            return
    
    # Upload data files
    print(f"\n📊 Uploading data files to '{CONTAINER_DATA}' container...")
    base_dir = _REPO
    success_count = 0
    for filename in DATA_FILES:
        file_path = base_dir / filename
        if upload_file(blob_service_client, CONTAINER_DATA, file_path, filename):
            success_count += 1
    
    print(f"\n✅ Uploaded {success_count}/{len(DATA_FILES)} data files")
    
    # Upload asset files
    print(f"\n🎨 Uploading asset files to '{CONTAINER_ASSETS}' container...")
    success_count = 0
    for filename in ASSET_FILES:
        file_path = base_dir / filename
        if upload_file(blob_service_client, CONTAINER_ASSETS, file_path, filename):
            success_count += 1
    
    print(f"\n✅ Uploaded {success_count}/{len(ASSET_FILES)} asset files")
    print("\n🎉 Upload complete!")


if __name__ == "__main__":
    main()

