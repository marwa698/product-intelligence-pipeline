"""
etl/blob_storage.py  -  copies the RAW scraped JSON files to Azure Blob Storage.

Why: the raw file is the evidence of what the website really said on that day. On the VM it lives on the disk
(data/raw); a copy in Blob Storage survives even if the VM is deleted, and can be opened from the Azure Portal.

Settings (in .env on the VM, never in Git):
    AZURE_STORAGE_CONNECTION_STRING   from Portal > Storage account > Access keys
    AZURE_BLOB_CONTAINER              container name, default "raw-json" (created automatically if missing)

Blob name:  YYYY-MM-DD/<file name>      e.g.  2026-12-09/products_s4_2026-12-09.json

The upload NEVER stops the pipeline: if the setting is empty, the package is missing or Azure is not reachable,
it only writes a log line and returns None.

Upload old files by hand (inside the Airflow worker):
    docker compose exec airflow-worker python -m etl.blob_storage data/raw
"""
import logging
import os
import sys
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)


def upload_raw(path, container=None, day=None):
    """Uploads one raw JSON file. Returns the blob name, or None if nothing was uploaded."""
    conn = (os.getenv("AZURE_STORAGE_CONNECTION_STRING") or "").strip()
    if not conn:
        log.info("Blob upload skipped: AZURE_STORAGE_CONNECTION_STRING is not set.")
        return None
    container = container or os.getenv("AZURE_BLOB_CONTAINER", "raw-json")
    name = f"{day or date.today().isoformat()}/{Path(path).name}"
    try:
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.blob import BlobServiceClient

        client = BlobServiceClient.from_connection_string(conn).get_container_client(container)
        try:
            client.create_container()
        except ResourceExistsError:
            pass
        with open(path, "rb") as f:
            client.upload_blob(name, f, overwrite=True)           # the same day again -> replaced, not duplicated
        log.info("Raw file uploaded to Azure Blob: %s/%s", container, name)
        return name
    except Exception as e:                                        # never break the pipeline because of a copy
        log.warning("Blob upload failed for %s: %s", path, str(e)[:200])
        return None


def main(argv=None):
    """python -m etl.blob_storage <file or folder> ...  (the day is read from the file's modified date)."""
    args = (argv if argv is not None else sys.argv[1:]) or ["data/raw"]
    files = []
    for a in args:
        p = Path(a)
        files += sorted(p.glob("products_*.json")) if p.is_dir() else [p]
    done = 0
    for f in files:
        day = date.fromtimestamp(f.stat().st_mtime).isoformat()
        if upload_raw(str(f), day=day):
            done += 1
            print("uploaded", f.name)
    print(f"{done} of {len(files)} file(s) uploaded")
    return 0 if done == len(files) else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
