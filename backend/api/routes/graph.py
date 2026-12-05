from __future__ import annotations

from fastapi import HTTPException,Query,Request,Depends,APIRouter
from backend.utils.pydantic_models import EntityResponse,PathResponse,EdgeType

def _get_storage(request: Request):
    return request.app.state.storage

router=APIRouter()

@router.get("/graph/data")
def get_full_graph(doc_id: list[str] | None = Query(default=None), storage=Depends(_get_storage)):
    """Get the library graph or the relationships sourced from selected documents."""
    if not storage:
        raise HTTPException(status_code=503,detail="Storage not initialized")
    if doc_id:
        documents = set(doc_id)
        with storage.index_access.read():
            return storage.graph.get_full_graph(documents, storage.metadata.get_chunk_ids_for_docs(documents))
    return storage.graph.get_full_graph()


@router.get("/graph/entity/{name}",response_model=EntityResponse)
async def get_entity(name: str,
                     storage=Depends(_get_storage)):
    """
    Look up an entity in the knowledge graph and its connections.
    """
    if not storage:
        raise HTTPException(status_code=503,detail="Storage not initialized")
    node=storage.graph.get_node(name)
    if not node:
        raise HTTPException(status_code=404,detail=f"Entity '{name}' not found")
    connections=storage.graph.get_connections(name)

    return EntityResponse(
        name=node.get("name",name),
        node_type=node.get("node_type","Unknown"),
        properties=node.get("properties",{}),
        connections=connections,
        source_docs=node.get("source_doc_ids",[]),
    )


@router.get("/graph/path",response_model=PathResponse)
async def get_path(
    source: str=Query(...,description="Source entity name"),
    target: str=Query(...,description="Target entity name"),edge_type: EdgeType | None = None, storage=Depends(_get_storage),):

    """
    Find shortest path between two entities in the knowledge graph.
    """
    if not storage:
        raise HTTPException(status_code=503,detail="Storage not initialized")

    result = storage.graph.path_result(source, target, edge_type)
    return PathResponse(source=source, target=target, **result)
