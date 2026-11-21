from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Lock

import structlog

from backend.infra.graph_store import GraphStore
from backend.infra.vector_store import VectorStore
from backend.infra.metadata_store import MetadataStore
from backend.utils.pydantic_models import ExtractionResult, TextChunk, UnifiedDocument

logger=structlog.get_logger(__name__)

class StorageManager:
    """
    Unified facade over all three storage backends.
    """

    def __init__(self,
                 base_dir:str="storage",
                 mongo_uri:str="mongodb://localhost:27017",
                 mongo_db:str="graphrag"):
        
        self.write_lock = Lock()
        os.makedirs(base_dir,exist_ok=True)
        self.graph=GraphStore(persist_path=os.path.join(base_dir,"graph.json"))
        self.vectors=VectorStore(persist_dir=os.path.join(base_dir,"chroma"))
        self.metadata=MetadataStore(mongo_uri=mongo_uri,db_name=mongo_db)
        self._pending_ingest = Path(base_dir) / "pending-ingest.json"
        self.recover_pending_ingest()
        logger.info("storage manager initialized",base_dir=base_dir)

    def recover_pending_ingest(self):
        """Recover an interrupted write before serving requests or accepting new writes."""
        if not self._pending_ingest.exists():
            return
        pending = json.loads(self._pending_ingest.read_text(encoding="utf-8"))
        if not self.graph.committed_document_ids().issuperset(pending["documents"]):
            self.metadata.delete_documents(pending["documents"])
            self.vectors.delete_chunks(pending["chunks"])
        self._pending_ingest.unlink()

    def commit_ingest(
        self, documents: list[UnifiedDocument], chunks: list[TextChunk], extractions: list[ExtractionResult]
    ):
        """Commit a prepared batch while the caller holds the storage write lock."""
        doc_ids = [doc.doc_id for doc in documents]
        pending = {"documents": doc_ids, "chunks": [chunk.chunk_id for chunk in chunks]}
        temporary = self._pending_ingest.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(pending, file)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(self._pending_ingest)

        try:
            for offset in range(0, len(chunks), 256):
                self.vectors.add_chunks(chunks[offset:offset + 256])
            for doc in documents:
                self.metadata.insert_document(doc)
            self.metadata.insert_chunks(chunks)
            self.graph.apply_extractions(extractions, doc_ids)
        except Exception:
            try:
                self.recover_pending_ingest()
            except Exception:
                logger.exception("ingest_rollback_failed", document_ids=doc_ids)
            raise

        try:
            self._pending_ingest.unlink()
        except OSError:
            # The graph commit marker distinguishes this from an interrupted write.
            logger.exception("ingest_journal_cleanup_failed", document_ids=doc_ids)

    def persist_all(self):
        self.graph.persist()
        logger.info("all_stores_persisted")

    def stats(self)->dict:
        g_stats=self.graph.stats()
        return {
            "total_documents":self.metadata.count_documents(),
            "total_chunks":self.metadata.count_chunks(),
            "total_nodes":g_stats["total_nodes"],
            "total_edges":g_stats["total_edges"],
            "doc_type_counts":self.metadata.doc_type_counts(),
            "node_type_counts":g_stats["node_type_counts"],
            "edge_type_counts":g_stats["edge_type_counts"],
            }

    def clear_all(self):
        with self.write_lock:
            self.recover_pending_ingest()
            self.graph.clear()
            self.vectors.clear()
            self.metadata.clear()
        logger.warning("all_stores_cleared")
