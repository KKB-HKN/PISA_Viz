"""
Azure Blob Storage Configuration
Mimics the setup from visualization_Avinash.ipynb
"""
import os
from azure.storage.blob import BlobServiceClient
from io import BytesIO

try:
    import pyogrio  # noqa: F401
    _HAS_PYOGRIO = True
except Exception:
    _HAS_PYOGRIO = False

# Configuration from environment variables - support both connection string and account/key
AZURE_STORAGE_CONNECTION_STRING = os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")

# Account name and key (alternative to connection string, matching notebook approach)
AZURE_STORAGE_ACCOUNT_NAME = os.getenv("AZURE_STORAGE_ACCOUNT_NAME", "uvapisaabwdevsa")
# Set via environment in production (do not commit secrets).
AZURE_STORAGE_ACCOUNT_KEY = os.getenv("AZURE_STORAGE_ACCOUNT_KEY", "")

# Blob container names (matching notebook Variable dictionary)
AZURE_BLOB_BOUNDARIES = os.getenv("AZURE_BLOB_BOUNDARIES", "boundaries-data")
AZURE_BLOB_FACILITIES = os.getenv("AZURE_BLOB_FACILITIES", "facilities-data")
AZURE_BLOB_POPULATION = os.getenv("AZURE_BLOB_POPULATION", "population-data")
AZURE_BLOB_ISOCHRONES = os.getenv("AZURE_BLOB_ISOCHRONES", "isochrones-data")
AZURE_BLOB_GRID_ISOCHRONES = os.getenv("AZURE_BLOB_GRID_ISOCHRONES", "grid-isochrones-data")
AZURE_BLOB_OPTIMIZATION = os.getenv("AZURE_BLOB_OPTIMIZATION", "optimization")
AZURE_BLOB_REPORTING = os.getenv("AZURE_BLOB_REPORTING", "reporting-data")

# Legacy container names (for backward compatibility)
AZURE_STORAGE_CONTAINER_DATA = os.getenv("AZURE_STORAGE_CONTAINER_DATA", "data")
AZURE_STORAGE_CONTAINER_ASSETS = os.getenv("AZURE_STORAGE_CONTAINER_ASSETS", "assets")

# Flag to check if Azure Blob Storage is configured
USE_AZURE_BLOB = bool(AZURE_STORAGE_CONNECTION_STRING or (AZURE_STORAGE_ACCOUNT_NAME and AZURE_STORAGE_ACCOUNT_KEY))

# Initialize blob service client
_blob_service_client = None

def get_blob_service_client():
    """Get or create blob service client - matches notebook approach"""
    global _blob_service_client
    if _blob_service_client is None:
        if AZURE_STORAGE_CONNECTION_STRING:
            # Use connection string if provided
            _blob_service_client = BlobServiceClient.from_connection_string(
                AZURE_STORAGE_CONNECTION_STRING
            )
        elif AZURE_STORAGE_ACCOUNT_NAME and AZURE_STORAGE_ACCOUNT_KEY:
            # Use account name and key (matching notebook approach)
            account_url = f"https://{AZURE_STORAGE_ACCOUNT_NAME}.blob.core.windows.net"
            _blob_service_client = BlobServiceClient(
                account_url=account_url,
                credential=AZURE_STORAGE_ACCOUNT_KEY
            )
        else:
            raise ValueError(
                "Azure Storage credentials not configured. "
                "Please set either AZURE_STORAGE_CONNECTION_STRING or "
                "both AZURE_STORAGE_ACCOUNT_NAME and AZURE_STORAGE_ACCOUNT_KEY."
            )
    return _blob_service_client

def _safe_print(s: str) -> None:
    """Print string safely on Windows when console encoding cannot represent Unicode."""
    import sys
    try:
        print(s)
    except UnicodeEncodeError:
        print(s.encode(sys.stdout.encoding or "utf-8", errors="replace").decode(sys.stdout.encoding or "utf-8"))
    sys.stdout.flush()


def read_blob_as_bytes(container_name: str, blob_name: str, timeout: int = 300) -> bytes:
    """Read a blob as bytes with extended timeout for large files"""
    import sys
    _safe_print(f"    [BLOB READ] Reading {blob_name} from container {container_name}...")

    try:
        blob_client = get_blob_service_client().get_blob_client(
            container=container_name, blob=blob_name
        )

        # Check if blob exists first
        try:
            props = blob_client.get_blob_properties()
            blob_size = props.size
            _safe_print(f"    [BLOB INFO] Blob size: {blob_size:,} bytes")
        except Exception as e:
            _safe_print(f"    [BLOB ERROR] Blob does not exist or cannot access: {e}")
            raise

        # Download with extended timeout for large files
        _safe_print(f"    [BLOB DOWNLOAD] Downloading (timeout: {timeout}s)...")
        download_stream = blob_client.download_blob(timeout=timeout)
        data = download_stream.readall()
        _safe_print(f"    [BLOB OK] Downloaded {len(data):,} bytes")
        return data
    except Exception as e:
        error_msg = str(e)
        _safe_print(f"    [BLOB FATAL] Error reading blob {blob_name}: {error_msg[:300]}")
        raise

def read_blob_as_text(container_name: str, blob_name: str) -> str:
    """Read a blob as text"""
    return read_blob_as_bytes(container_name, blob_name).decode("utf-8")

def read_blob_to_file(container_name: str, blob_name: str, local_path: str):
    """Download a blob to a local file (for libraries that need file paths)"""
    blob_client = get_blob_service_client().get_blob_client(
        container=container_name, blob=blob_name
    )
    with open(local_path, "wb") as f:
        blob_client.download_blob().download_to_stream(f)

def get_blob_url(container_name: str, blob_name: str) -> str:
    """Get the URL for a blob (for serving images/assets)"""
    blob_client = get_blob_service_client().get_blob_client(
        container=container_name, blob=blob_name
    )
    return blob_client.url

def blob_exists(container_name: str, blob_name: str) -> bool:
    """Check if a blob exists"""
    try:
        blob_client = get_blob_service_client().get_blob_client(
            container=container_name, blob=blob_name
        )
        blob_client.get_blob_properties()
        return True
    except Exception:
        return False


def list_blob_names(container_name: str, prefix: str = "") -> list[str]:
    """List blob names within a container by prefix."""
    try:
        container = get_blob_service_client().get_container_client(container_name)
        return [b.name for b in container.list_blobs(name_starts_with=prefix)]
    except Exception:
        return []

# Helper function to read GeoJSON from blob storage
def read_geojson_from_blob(container_name: str, blob_name: str):
    """Read GeoJSON file from blob storage and return as GeoDataFrame"""
    import geopandas as gpd
    from io import BytesIO

    def _gpd_read(path_or_bytes):
        if _HAS_PYOGRIO:
            return gpd.read_file(path_or_bytes, engine="pyogrio").to_crs("EPSG:4326")
        return gpd.read_file(path_or_bytes).to_crs("EPSG:4326")

    blob_data = read_blob_as_bytes(container_name, blob_name)
    return _gpd_read(BytesIO(blob_data))

# Helper function to read CSV from blob storage
def read_csv_from_blob(container_name: str, blob_name: str):
    """Read CSV file from blob storage and return as DataFrame"""
    import pandas as pd
    from io import BytesIO
    
    blob_data = read_blob_as_bytes(container_name, blob_name)
    return pd.read_csv(BytesIO(blob_data))

