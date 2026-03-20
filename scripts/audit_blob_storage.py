"""
Audit Azure Blob Storage: list all containers and blob paths.
Uses credentials from azure_config (AZURE_STORAGE_ACCOUNT_NAME / KEY or connection string).
Writes BLOB_AUDIT_RESULT.md with container/folder/file structure.

Run: python audit_blob_storage.py [--containers] [--sample]
  --containers  List only container names (quick).
  --sample      For each container, sample first few blobs and print schema (slower).
  --out FILE    Write markdown to FILE (default: BLOB_AUDIT_RESULT.md).
"""
from pathlib import Path
import sys
_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

try:
    from vizdash.azure_config import (
        get_blob_service_client,
        AZURE_BLOB_BOUNDARIES,
        AZURE_BLOB_FACILITIES,
        AZURE_BLOB_POPULATION,
        AZURE_BLOB_REPORTING,
        AZURE_BLOB_OPTIMIZATION,
        AZURE_STORAGE_CONTAINER_ASSETS,
        list_blob_names,
        read_blob_as_bytes,
    )
except Exception as e:
    print("Azure config failed:", e)
    sys.exit(1)


def list_all_containers():
    """List all container names in the storage account."""
    client = get_blob_service_client()
    return [c.name for c in client.list_containers()]


def list_blobs_quiet(container_name: str, prefix: str = "", max_items: int = 500) -> list[str]:
    """List blob names without downloading; avoids stream download errors."""
    try:
        container = get_blob_service_client().get_container_client(container_name)
        names = []
        for i, b in enumerate(container.list_blobs(name_starts_with=prefix)):
            if max_items and i >= max_items:
                break
            names.append(b.name)
        return names
    except Exception:
        return []


def blob_tree(container_name: str, prefix: str = "", max_blobs: int = 2000) -> dict:
    """Build a tree of blob names: folder -> list of files (and subfolders as keys)."""
    names = list_blob_names(container_name, prefix)
    if max_blobs and len(names) > max_blobs:
        names = names[:max_blobs]
    tree = defaultdict(list)
    for n in sorted(names):
        rest = n[len(prefix):].lstrip("/") if prefix else n
        parts = rest.split("/")
        if len(parts) == 1:
            tree["."].append(parts[0])
        else:
            folder = "/".join(parts[:-1])
            tree[folder].append(parts[-1])
    return dict(tree)


def summarize_container(container_name: str, prefix: str = "", max_list: int = 500) -> tuple[list[str], dict]:
    """Return (list of all blob names up to max_list, tree summary). Uses list_blobs_quiet to avoid stream errors."""
    names = list_blobs_quiet(container_name, prefix, max_list)
    tree = defaultdict(list)
    for n in sorted(names):
        rest = n[len(prefix):].lstrip("/") if prefix else n
        parts = rest.split("/")
        if len(parts) == 1:
            tree["."].append(parts[0])
        else:
            folder = "/".join(parts[:-1])
            tree[folder].append(parts[-1])
    return names, dict(tree)


def sample_blob_schema(container_name: str, blob_name: str) -> str:
    """Read a small part of the blob and return a short schema description."""
    try:
        raw = read_blob_as_bytes(container_name, blob_name, timeout=30)
    except Exception as e:
        return f"(read error: {e})"
    if len(raw) > 100_000:
        raw = raw[:100_000]
    s = raw.decode("utf-8", errors="replace")
    if blob_name.endswith(".json"):
        try:
            d = json.loads(s)
            if isinstance(d, dict):
                keys = list(d.keys())[:20]
                return f"JSON keys: {keys}"
            if isinstance(d, list):
                return f"JSON array length: {len(d)}, first item keys: {list(d[0].keys()) if d and isinstance(d[0], dict) else 'N/A'}"
        except Exception:
            return "JSON (parse failed)"
    if blob_name.endswith(".csv"):
        lines = s.split("\n")[:5]
        return f"CSV cols: {lines[0][:200] if lines else 'empty'}"
    if blob_name.endswith(".geojson") or blob_name.endswith(".json"):
        try:
            d = json.loads(s)
            if "features" in d:
                n = len(d.get("features", []))
                props = set()
                for f in (d.get("features") or [])[:3]:
                    props.update((f.get("properties") or {}).keys())
                return f"GeoJSON features: {n}, property keys: {sorted(props)[:15]}"
        except Exception:
            pass
    return f"raw {len(raw)} bytes"


def main():
    ap = argparse.ArgumentParser(description="Audit Azure Blob Storage structure")
    ap.add_argument("--containers", action="store_true", help="List only container names")
    ap.add_argument("--sample", action="store_true", help="Sample blob schemas (slower)")
    ap.add_argument("--out", default="BLOB_AUDIT_RESULT.md", help="Output markdown file")
    ap.add_argument("--max-blobs", type=int, default=800, help="Max blobs per container to list")
    args = ap.parse_args()

    out_path = Path(args.out)
    lines = []

    def w(s: str = ""):
        lines.append(s)

    w("# Azure Blob Storage Audit")
    w("")
    w("Storage account is configured via `azure_config` (AZURE_STORAGE_ACCOUNT_NAME / KEY or connection string).")
    w("")

    # List containers
    try:
        containers = list_all_containers()
    except Exception as e:
        w(f"**Error listing containers:** {e}")
        out_path.write_text("\n".join(lines), encoding="utf-8")
        print("Error:", e)
        return 1

    w("## All containers in storage account")
    w("")
    for c in sorted(containers):
        w(f"- `{c}`")
    w("")

    if args.containers:
        out_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"Containers: {len(containers)}. Wrote {out_path}")
        return 0

    # Containers used by the app
    app_containers = [
        ("boundaries-data", AZURE_BLOB_BOUNDARIES, "Admin boundaries (admin1) per country"),
        ("facilities-data", AZURE_BLOB_FACILITIES, "Healthcare facilities GeoJSON per country"),
        ("population-data", AZURE_BLOB_POPULATION, "Pockets: summary, home, pareto, province_pop per country"),
        ("reporting-data", AZURE_BLOB_REPORTING, "Reporting CSVs (facility coverage, etc.)"),
        ("optimization", AZURE_BLOB_OPTIMIZATION, "Optimization outputs (suggested hospitals)"),
        ("assets", AZURE_STORAGE_CONTAINER_ASSETS, "Static assets (images)"),
    ]

    w("## App containers (from azure_config)")
    w("")
    w("| Container (config name) | Purpose |")
    w("|------------------------|--------|")
    for label, cname, purpose in app_containers:
        exists = cname in containers
        w(f"| `{cname}` {'✓' if exists else '(not found)'} | {purpose} |")
    w("")

    for label, container_name, purpose in app_containers:
        if container_name not in containers:
            w(f"## Container: {container_name} (not found)")
            w("")
            continue
        w(f"## Container: `{container_name}`")
        w("")
        w(f"**Purpose:** {purpose}")
        w("")

        names, tree = summarize_container(container_name, "", max_list=args.max_blobs)
        w(f"**Blobs listed (max {args.max_blobs}):** {len(names)}")
        w("")

        # Top-level folders (prefixes before first /)
        prefixes = set()
        for n in names:
            if "/" in n:
                prefixes.add(n.split("/", 1)[0])
            else:
                prefixes.add("(root)")
        w("**Top-level prefixes (folders/countries):**")
        for p in sorted(prefixes):
            count = sum(1 for n in names if n.startswith(p + "/") or (p == "(root)" and "/" not in n))
            w(f"- `{p}` ({count} blobs)")
        w("")

        # Tree view (group by first path segment)
        w("**Structure (sample):**")
        w("```")
        for folder in sorted(tree.keys())[:60]:
            files = tree[folder]
            if folder == ".":
                for f in files[:25]:
                    w(f"  {f}")
                if len(files) > 25:
                    w(f"  ... and {len(files) - 25} more")
            else:
                w(f"  {folder}/")
                for f in files[:10]:
                    w(f"    {f}")
                if len(files) > 10:
                    w(f"    ... and {len(files) - 10} more")
        if len(tree) > 60:
            w("  ...")
        w("```")
        w("")

        if args.sample:
            w("**Sample blob schemas:**")
            w("")
            sampled = 0
            for n in names:
                if sampled >= 8:
                    break
                if n.endswith((".json", ".geojson", ".csv")):
                    schema = sample_blob_schema(container_name, n)
                    w(f"- `{n}`")
                    w(f"  - {schema}")
                    w("")
                    sampled += 1
        w("")

    # Expected paths used by the app (for reference)
    w("---")
    w("## Expected paths used by the app (reference)")
    w("")
    w("| Data | Container | Path pattern |")
    w("|------|-----------|---------------|")
    w("| Admin1 boundaries | boundaries-data | `{country}/{country}_geo_boundaries_admin.geojson` or `{country}/boundaries.geojson` |")
    w("| Facilities | facilities-data | `{country}/{country}_current_hospitals.geojson` or `*_facilities_data.geojson` |")
    w("| Province summary | population-data | `{country}/pockets/summary/province_summary.csv` |")
    w("| Choropleth | population-data | `{country}/pockets/summary/choropleth_gdf.geojson` |")
    w("| PMTS | population-data | `{country}/pockets/summary/province_mode_threshold_stats.csv` |")
    w("| World summary | population-data | `{country}/pockets/home/world_summary.json` |")
    w("| World outline | population-data | `{country}/pockets/home/world_outline.geojson` |")
    w("| Pareto | population-data | `{country}/pockets/pareto/{province}.csv` |")
    w("| Province pop | population-data | `{country}/pockets/province_pop/{province}.csv` |")
    w("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {out_path} ({len(lines)} lines).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
