import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.config import get_settings
from app.deps import get_app_state
from ingest.connectors.confluence import ConfluenceConnector
from ingest.connectors.google_drive import GoogleDriveConnector
from ingest.connectors.local import LocalConnector
from ingest.connectors.seed import SeedConnector
from ingest.connectors.sharepoint import SharePointConnector
from ingest.parse import SUPPORTED_SUFFIXES
from ops.metrics import INGEST_DOCS

router = APIRouter(prefix="/ingest", tags=["ingest"])


def _connectors(state):
    settings = state.settings
    return {
        "seed": SeedConnector(settings.seed_runbooks_dir),
        "sharepoint": SharePointConnector(
            settings.sharepoint_tenant_id,
            settings.sharepoint_client_id,
            settings.sharepoint_client_secret,
            settings.sharepoint_site_url,
            settings.sharepoint_drive_path,
        ),
        "google_drive": GoogleDriveConnector(
            settings.google_service_account_json,
            settings.google_drive_folder_id,
        ),
        "confluence": ConfluenceConnector(
            settings.confluence_url,
            settings.confluence_email,
            settings.confluence_api_token,
            settings.confluence_space_key,
        ),
    }


async def _invalidate_answers(state, result: dict) -> None:
    """Cached answers may cite stale chunks once the index changes."""
    if result.get("ingested_chunks", 0) and state.rag is not None:
        await state.rag.clear_query_cache()


@router.post("/seed")
async def ingest_seed(request: Request):
    state = get_app_state(request)
    connector = SeedConnector(state.settings.seed_runbooks_dir)
    result = await state.ingest.sync_connector(connector)
    INGEST_DOCS.labels(source="seed", status=result.get("status", "ok")).inc()
    await state.ingest.record_sync("seed", result)
    await _invalidate_answers(state, result)
    return result


@router.post("/local")
async def ingest_local(
    request: Request,
    files: Annotated[list[UploadFile], File(...)],
):
    state = get_app_state(request)
    settings = state.settings
    if len(files) > settings.max_upload_files:
        raise HTTPException(413, f"Too many files: at most {settings.max_upload_files} per upload")
    max_bytes = settings.max_upload_mb * 1024 * 1024
    paths: list[Path] = []
    rejected: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        for upload in files:
            name = Path(upload.filename or "upload.txt").name
            if Path(name).suffix.lower() not in SUPPORTED_SUFFIXES:
                rejected.append(f"{name}: unsupported file type")
                continue
            data = await upload.read(max_bytes + 1)
            if len(data) > max_bytes:
                rejected.append(f"{name}: larger than {settings.max_upload_mb} MB")
                continue
            dest = tmp_path / name
            dest.write_bytes(data)
            paths.append(dest)
        connector = LocalConnector(paths)
        documents = await connector.list_documents()
        result = await state.ingest.ingest_documents(documents)
        problems = rejected + connector.errors
        if problems:
            result["failed_documents"] += len(problems)
            result["errors"] = problems + result["errors"]
        result["connector"] = "local"
        result["status"] = "ok"
    INGEST_DOCS.labels(source="local", status="ok").inc()
    await state.ingest.record_sync("local", result)
    await _invalidate_answers(state, result)
    return result


@router.post("/sync/{source}")
async def sync_source(source: str, request: Request):
    state = get_app_state(request)
    connectors = _connectors(state)
    if source not in connectors:
        return {"status": "error", "message": f"Unknown source: {source}"}
    result = await state.ingest.sync_connector(connectors[source])
    INGEST_DOCS.labels(source=source, status=result.get("status", "ok")).inc()
    await state.ingest.record_sync(source, result)
    await _invalidate_answers(state, result)
    return result


@router.get("/status")
async def ingest_status(request: Request):
    state = get_app_state(request)
    settings = get_settings()
    connectors = _connectors(state)
    configured = {name: conn.configured() for name, conn in connectors.items()}
    return {
        "connectors": configured,
        "last_sync": await state.ingest.connector_status(),
        "seed_dir": str(settings.seed_runbooks_dir),
    }