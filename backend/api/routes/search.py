from __future__ import annotations

from fastapi import HTTPException, Query, Request,APIRouter,Depends
from backend.utils.pydantic_models import SearchResponse
from backend.graph.retrieval import retrieve_vector,merge_evidence,retrieve_graph

def _get_storage(request: Request):
    return request.app.state.storage

router=APIRouter()


@router.get("/search",response_model=SearchResponse)
def search(
    q:str=Query(...,description="Search query"),
    mode:str=Query("hybrid",description="Search mode: semantic, lexical, or hybrid"),
    limit:int=Query(10,ge=1,le=50,description="Max results",),
    storage=Depends(_get_storage),):

    """
    Search the knowledge base using semantic, lexical, or hybrid mode.
    """
    if not storage:
        raise HTTPException(status_code=503, detail="Storage not initialized")

    with storage.index_access.read():
        if mode == "hybrid":
            graph = retrieve_graph(q, storage, max_results=limit)
            semantic = retrieve_vector(q, storage, limit)
            lexical = retrieve_vector(q, storage, limit, "lexical")
            results = merge_evidence(graph, semantic, max_results=limit, lexical_results=lexical)
        else:
            results = retrieve_vector(q, storage, limit, mode)

    return SearchResponse(results=results,total=len(results))

