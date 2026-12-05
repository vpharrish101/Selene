from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Condition, Lock
from contextlib import contextmanager
from uuid import uuid4

from backend.ETL import ETL_main
from backend.utils.extraction import chunk_text

import structlog

from backend.infra.graph_store import GraphStore
from backend.infra.vector_store import VectorStore
from backend.infra.metadata_store import MetadataStore
from backend.utils.pydantic_models import ExtractionResult, TextChunk, UnifiedDocument

logger=structlog.get_logger(__name__)

class IndexAccess:
    """Let concurrent retrievals finish on one generation before switching indexes."""

    def __init__(self):
        self.condition = Condition()
        self.readers = 0
        self.writers = 0

    @contextmanager
    def read(self):
        with self.condition:
            self.condition.wait_for(lambda: not self.writers)
            self.readers += 1
        try:
            yield
        finally:
            with self.condition:
                self.readers -= 1
                self.condition.notify_all()

    @contextmanager
    def write(self):
        # Writers already serialize on StorageManager.write_lock.
        with self.condition:
            self.writers += 1
            try:
                self.condition.wait_for(lambda: not self.readers)
                yield
            finally:
                self.writers -= 1
                self.condition.notify_all()


class StorageManager:
    """
    Unified facade over all three storage backends.
    """

    def __init__(self,
                 base_dir:str="storage",
                 mongo_uri:str="mongodb://localhost:27017",
                 mongo_db:str="graphrag"):
        
        self.write_lock = Lock()
        self.index_access = IndexAccess()
        os.makedirs(base_dir,exist_ok=True)
        self.graph=GraphStore(persist_path=os.path.join(base_dir,"graph.json"))
        generation = self.graph.index_generation
        self.vectors = VectorStore(os.path.join(base_dir, "chroma"), self._vector_name(generation))
        self.metadata = MetadataStore(mongo_uri=mongo_uri, db_name=mongo_db, chunk_collection=self._chunk_name(generation))
        self._pending_rebuild = Path(base_dir) / "pending-rebuild.json"
        self.recover_rebuild()
        self._pending_ingest = Path(base_dir) / "pending-ingest.json"
        self.recover_pending_ingest()
        logger.info("storage manager initialized",base_dir=base_dir)

    @staticmethod
    def _vector_name(generation):
        return f"graphrag_chunks_{generation}" if generation else "graphrag_chunks"

    @staticmethod
    def _chunk_name(generation):
        return f"chunks_{generation}" if generation else "chunks"

    def recover_rebuild(self):
        if not self._pending_rebuild.exists():
            return
        journal = json.loads(self._pending_rebuild.read_text())
        committed = self.graph.index_generation == journal["new"]
        generation = journal["old"] if committed else journal["new"]
        vector_base = self._vector_name(generation)
        active_name = journal["old_vector"] if committed else vector_base
        self.metadata.discard_chunks(self._chunk_name(generation))
        self.vectors.discard_index(vector_base, active_name)
        self._pending_rebuild.unlink()

    def rebuild_all(self):
        """Rechunk the original normalized documents and publish all three derived indexes together."""
        self.recover_rebuild()
        generation = uuid4().hex
        staged_graph = self.graph.empty_snapshot()
        journal = {"old": self.graph.index_generation, "new": generation,
                   "old_vector": self.vectors.collection.name}
        self._write_journal(self._pending_rebuild, journal)
        documents, count = [], 0
        try:
            staged_meta = self.metadata.stage_chunks(self._chunk_name(generation))
            staged_vectors = self.vectors.stage_collection(self._vector_name(generation))
            for doc in self.metadata.iter_documents():
                chunks = chunk_text(doc, doc.doc_id)
                # Keep old citations valid for passages whose text and position survived.
                existing = {(r["chunk_index"], r["text"]): r["chunk_id"]
                            for r in self.metadata.get_chunks_for_doc(doc.doc_id)}
                for chunk in chunks:
                    chunk.chunk_id = existing.get((chunk.chunk_index, chunk.text), chunk.chunk_id)
                staged_graph.add_extraction(ETL_main(doc, chunks), doc.doc_id)
                staged_meta.insert_chunks(chunks)
                for offset in range(0, len(chunks), 256):
                    staged_vectors.add_chunks(chunks[offset:offset + 256])
                documents.append(doc.doc_id)
                count += len(chunks)
            if self.graph.committed_document_ids().difference(documents) or (not documents and self.graph.graph):
                raise ValueError("Stored source documents are missing. Restore the document registry before rebuilding.")
            staged_graph.graph.graph.update(index_generation=generation, committed_document_ids=documents)
            with self.index_access.write():
                self.graph.publish(staged_graph)
                self.metadata, self.vectors = staged_meta, staged_vectors
        finally:
            self.recover_rebuild()
        return {"documents_reindexed": len(documents), "chunks_indexed": count, **self.graph.stats()}

    @staticmethod
    def _write_journal(path, record):
        temporary = path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(record, file)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)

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
        self._write_journal(self._pending_ingest, pending)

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
        with self.write_lock, self.index_access.write():
            self.recover_pending_ingest()
            self.graph.clear()
            self.vectors.clear()
            self.metadata.clear()
            self.graph.persist()
        logger.warning("all_stores_cleared")
