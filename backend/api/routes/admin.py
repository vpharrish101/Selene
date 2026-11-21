from __future__ import annotations

from fastapi import HTTPException,Request,APIRouter,Depends
from backend.utils.pydantic_models import StatsResponse



def _get_storage(request: Request):
    return request.app.state.storage

router=APIRouter()

@router.post("/reindex")
def reindex(storage=Depends(_get_storage)):
    """Replace the vector collection after rebuilding it from stored chunks."""
    if not storage:
        raise HTTPException(status_code=503, detail="Storage not initialized")

    with storage.write_lock:
        storage.recover_pending_ingest()
        total_docs = storage.metadata.count_documents()
        storage.vectors.rebuild(storage.metadata.iter_chunk_batches())
        total_chunks = storage.vectors.count()

    return {
        "status": "ok",
        "documents_reindexed": total_docs,
        "chunks_indexed": total_chunks,
    }


@router.get("/stats",response_model=StatsResponse)
async def stats(storage=Depends(_get_storage)):
    """
    Get system statistics.
    """
    if not storage:
        raise HTTPException(status_code=503,detail="Storage not initialized")
    return StatsResponse(**storage.stats())


