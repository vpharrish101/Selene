from __future__ import annotations

from fastapi import HTTPException,Query,Request,Depends,APIRouter
from backend.graph.pipeline import retrieval_pipeline

def _get_storage(request: Request):
    return request.app.state.storage

router=APIRouter()

@router.get("/debug/retrieval")
def debug_retrieval(q:str=Query(...,description="Debug query"),
                          max_results: int = Query(10, ge=1, le=50), storage=Depends(_get_storage)):
    """
    Debug endpoint showing raw retrieval results from all strategies.
    """
    
    if not storage:
        raise HTTPException(status_code=503,detail="Storage not initialized")

    state = retrieval_pipeline.invoke({"question": q, "storage": storage, "max_results": max_results})
    graph_results = state["graph_evidence"]
    vector_results = state["vector_evidence"]
    merged = state["merged_evidence"]

    return {
        "query": q,
        "classified_route": state["route"],
        "graph_results": [e.model_dump() for e in graph_results],
        "vector_results": [e.model_dump() for e in vector_results],
        "merged_results": [e.model_dump() for e in merged],
        "counts": {
            "graph": len(graph_results),
            "vector": len(vector_results),
            "merged": len(merged),
        },
    }


@router.get("/debug/graph")
async def debug_graph(
    entity: str=Query(...,description="Entity to inspect"),
    hops: int=Query(2,ge=1,le=4,description="Max hops for subgraph"),storage=Depends(_get_storage)):
    """
    Debug endpoint showing raw graph neighborhood.
    """

    if not storage:
        raise HTTPException(status_code=503,detail="Storage not initialized")

    node=storage.graph.get_node(entity)
    subgraph=storage.graph.multi_hop(entity,max_hops=hops)
    connections=storage.graph.get_connections(entity)

    return {
        "entity": entity,
        "node": node,
        "connections": connections,
        "subgraph": subgraph,
    }

