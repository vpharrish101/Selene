from __future__ import annotations

import json
from uuid import NAMESPACE_URL, uuid5

import mlflow

from typing import Any
from fastapi import HTTPException,Request,Depends,APIRouter
from backend.ETL import ETL_main
from backend.utils.logging import setup_logging,get_logger
from backend.utils.pydantic_models import IngestRequest,IngestResponse,DocType
from backend.utils.utilities import ModelUnavailable
from backend.utils.extraction import type_detn,normalize,chunk_text

setup_logging()
logger=get_logger(__name__,service="extraction")

def _get_storage(request: Request):
    return request.app.state.storage

router=APIRouter()

@router.post("/ingest", response_model=IngestResponse)
def ingest(request: IngestRequest, storage=Depends(_get_storage)):
    """Ingest a document or batch into metadata, vector and graph storage."""
    if not storage:
        raise HTTPException(status_code=503, detail="Storage not initialized")

    if request.documents:
        documents: list[dict[str, Any]] = request.documents
    elif request.content:
        documents = [request.content]
    elif request.raw_text and request.raw_text.strip():
        documents = [{"body": request.raw_text, "title": "Raw Text Input"}]
    else:
        raise HTTPException(status_code=400, detail="Provide content, documents, or raw_text")

    # Normalize and validate the full batch before writing to any store.
    normalized = {}
    try:
        for content in documents:
            doc_type = DocType(request.doc_type) if request.doc_type else type_detn(content)
            doc = normalize(content, doc_type)
            if not doc.body.strip():
                raise ValueError("Document body cannot be empty")
            canonical = doc.model_dump(mode="json", exclude={"doc_id", "ingested_at"})
            doc.doc_id = str(uuid5(NAMESPACE_URL, "selene:document:" + json.dumps(canonical, sort_keys=True)))
            normalized[doc.doc_id] = doc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    chunks = []
    extractions = []
    with storage.write_lock:
        try:
            storage.recover_pending_ingest()
        except Exception as exc:
            logger.exception("ingest_recovery_failed")
            raise HTTPException(status_code=503, detail="Ingest storage is temporarily unavailable.") from exc
        committed = storage.graph.committed_document_ids()
        pending_docs = [doc for doc_id, doc in normalized.items() if doc_id not in committed]
        try:
            for doc in pending_docs:
                doc_chunks = chunk_text(doc, doc.doc_id)
                for chunk in doc_chunks:
                    chunk.chunk_id = str(uuid5(NAMESPACE_URL, f"selene:chunk:{doc.doc_id}:{chunk.chunk_index}"))
                extractions.append(ETL_main(doc, doc_chunks))
                chunks.extend(doc_chunks)
        except ModelUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("ingest_preparation_failed")
            raise HTTPException(status_code=500, detail="Document preparation failed") from exc

        if pending_docs:
            try:
                storage.commit_ingest(pending_docs, chunks, extractions)
            except Exception as exc:
                logger.exception("ingest_write_failed")
                raise HTTPException(status_code=503, detail="Ingest could not commit. Retry the same input.") from exc

    total_entities = sum(len(extraction.entities) for extraction in extractions)
    total_edges = sum(len(extraction.edges) for extraction in extractions)
    if pending_docs:
        try:
            with mlflow.start_run(run_name=f"ingest_{len(pending_docs)}_docs"):
                mlflow.log_params({"doc_type": request.doc_type or "auto", "doc_count": len(pending_docs)})
                mlflow.log_metrics({
                    "entities_extracted": total_entities,
                    "edges_extracted": total_edges,
                    "chunks_indexed": len(chunks),
                })
        except Exception:
            logger.exception("ingest_metrics_failed")

    return IngestResponse(
        doc_ids=list(normalized),
        entities_extracted=total_entities,
        edges_extracted=total_edges,
        chunks_indexed=len(chunks),
        message=f"Ingested {len(pending_docs)} document(s). Reused {len(normalized) - len(pending_docs)}.",
    )
