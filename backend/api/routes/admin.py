from __future__ import annotations

from typing import Literal
from backend.utils.utilities import ModelUnavailable
from fastapi import HTTPException,Request,APIRouter,Depends
from backend.utils.pydantic_models import StatsResponse



def _get_storage(request: Request):
    return request.app.state.storage

router=APIRouter()

@router.post("/reindex")
def reindex(scope: Literal["vectors", "all"] = "vectors", storage=Depends(_get_storage)):
    """Rebuild embeddings, or rechunk and re-extract the full library from stored documents."""
    if not storage:
        raise HTTPException(status_code=503, detail="Storage not initialized")

    with storage.write_lock:
        storage.recover_pending_ingest()
        storage.recover_rebuild()
        if scope == "all":
            try:
                return {"status": "ok", **storage.rebuild_all()}
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            except ModelUnavailable as exc:
                raise HTTPException(503, str(exc)) from exc
        total_docs = storage.metadata.count_documents()
        storage.vectors.rebuild(storage.metadata.iter_chunk_batches())
        total_chunks = storage.vectors.count()

    return {
        "status": "ok",
        "documents_reindexed": total_docs,
        "chunks_indexed": total_chunks,
    }


@router.get("/stats",response_model=StatsResponse)
def stats(storage=Depends(_get_storage)):
    """
    Get system statistics.
    """
    if not storage:
        raise HTTPException(status_code=503,detail="Storage not initialized")
    with storage.index_access.read():
        return StatsResponse(**storage.stats())


