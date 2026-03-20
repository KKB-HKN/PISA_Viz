# Viz app PISA

## Layout

| Path | Purpose |
|------|---------|
| `vizdash/` | Runtime package: Dash app (`app.py`), UI, callbacks, Azure helpers, `data_loader` + `data_cache` for full local loads |
| `scripts/` | Data & deploy tooling: pockets, pareto, precomputed global.json, uploads, cache preload |
| `assets/css/` | `mapbox-gl.css`, `bootstrap.min.css` (served under `/assets/css/...`) |
| `assets/images/` | Logos & icons (served under `/images/...`) |
| `data_pockets/` | Local pocket build output (gitignored content) |
| `data_cache/` | Local cache dir (gitignored content) |
| `samples/Viz_new/` | Optional sample GeoJSON/CSV for offline pocket builds |

## Run locally

```bash
# from this directory; set Azure env vars or rely on local data_pockets / data_cache
pip install -r requirements.txt
python -c "from vizdash.app import app; app.run(debug=True, port=8050)"
```

## Azure zip

```powershell
.\build_deployment_zip.ps1
```

## Scripts

Run from **repository root** (`viz-app-lean/`). Included:

| Script | Role |
|--------|------|
| `build_precomputed_global.py` | Build/upload `viz_precomputed/global.json` |
| `build_minimal_pockets_all_countries.py` | Minimal pocket CSV/GeoJSON per country → blob |
| `build_pareto_all_countries.py` | Pareto pocket CSVs per province |
| `build_pockets.py` | Local pocket build from `samples/Viz_new/` |
| `build_pockets_blob.py` | Full / summary pocket build from Azure |
| `create_data_cache.py` | Aggregate cache + upload (uses `data_loader` / `data_cache`) |
| `preload_data_cache.py` | Download key blobs into `data_cache/` |
| `upload_pockets.py` | Upload `data_pockets/` tree to blob |
| `upload_data_to_blob.py` / `upload_to_blob.py` | Bulk upload data + assets |
| `upload_csv_only.py` | Single CSV upload helper |
| `inspect_blob_data.py` / `diagnose_data_flow.py` / `audit_blob_storage.py` | Diagnostics |
| `verify_plan.py` | Sanity-check blob + app loaders |

**Deploy helper:** `deploy/rebuild_pockets_allowed_countries.ps1` (pockets + precomputed + zip).

## Credentials

Set `AZURE_STORAGE_ACCOUNT_NAME` and `AZURE_STORAGE_ACCOUNT_KEY` (or connection string) in the environment — do not commit secrets.
