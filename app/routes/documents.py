from fastapi import APIRouter, HTTPException, Request

from app.deps import get_app_state

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("")
async def list_documents(request: Request):
    state = get_app_state(request)
    return {"documents": await state.ingest.store.list_documents()}


@router.delete("/{doc_id:path}")
async def delete_document(doc_id: str, request: Request):
    state = get_app_state(request)
    docs = {d["doc_id"]: d for d in await state.ingest.store.list_documents()}
    doc = docs.get(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"No indexed document with id {doc_id!r}")
    await state.ingest.remove_document(doc_id, doc["source"])
    if state.rag is not None:
        await state.rag.clear_query_cache()
    return {"status": "deleted", "doc_id": doc_id, "title": doc["title"], "chunks": doc["chunks"]}