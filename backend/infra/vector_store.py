from __future__ import annotations

import os
import re
from copy import copy
from collections import Counter
from heapq import nlargest
from pathlib import Path
from threading import RLock
from uuid import uuid4

import structlog

from backend.utils.pydantic_models import TextChunk
logger=structlog.get_logger(__name__)

class VectorStore:
    """
    ChromaDB persistent vector store for text chunks.
    """

    def __init__(self,
                 persist_dir:str="storage/chroma",
                 collection_name:str="graphrag_chunks"):
        
        import chromadb

        self.client = chromadb.PersistentClient(path=persist_dir)
        self._lock = RLock()
        self._embedder = None
        self.base_name = collection_name
        self._active_path = Path(persist_dir) / f"{collection_name}.active"
        active = self._active_path.read_text().strip() if self._active_path.exists() else None
        self.collection = (
            self.client.get_collection(active) if active else self.client.get_or_create_collection(
                name=collection_name, metadata={"hnsw:space": "cosine"}
            )
        )
        logger.info("vector_store_init", persist_dir=persist_dir, count=self.collection.count())

    def stage_collection(self, name):
        staged = copy(self)
        staged.base_name = name
        staged._active_path = self._active_path.with_name(f"{name}.active")
        staged.collection = self.client.create_collection(name=name, metadata={"hnsw:space": "cosine"})
        return staged

    def discard_index(self, base_name, active_name):
        if active_name in {getattr(c, "name", c) for c in self.client.list_collections()}:
            self.client.delete_collection(name=active_name)
        self._active_path.with_name(f"{base_name}.active").unlink(missing_ok=True)

    @property
    def embedder(self):
        with self._lock:
            if self._embedder is None:
                from langchain_huggingface import HuggingFaceEmbeddings
                self._embedder = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")
                logger.info("embedder_loaded", model="all-MiniLM-L6-v2")
            return self._embedder

    def _embed_chunks(self, chunks: list[TextChunk]):
        texts = [chunk.text for chunk in chunks]
        return {
            "ids": [chunk.chunk_id for chunk in chunks],
            "documents": texts,
            "embeddings": self.embedder.embed_documents(texts),
            "metadatas": [
                self._sanitize_metadata({**chunk.metadata, "doc_id": chunk.doc_id, "chunk_index": chunk.chunk_index})
                for chunk in chunks
            ],
        }

    def add_chunks(self, chunks: list[TextChunk]):
        if chunks:
            records = self._embed_chunks(chunks)
            with self._lock:
                self.collection.upsert(**records)
            logger.info("chunks_indexed", count=len(chunks))

    def delete_chunks(self, chunk_ids: list[str]):
        with self._lock:
            for offset in range(0, len(chunk_ids), 256):
                self.collection.delete(ids=chunk_ids[offset:offset + 256])

    def rebuild(self, batches):
        name = f"graphrag_chunks_{uuid4().hex}"
        replacement = self.client.create_collection(name=name, metadata={"hnsw:space": "cosine"})
        pending_path = self._active_path.with_name(f"{name}.pending")
        try:
            for chunks in batches:
                if chunks:
                    replacement.upsert(**self._embed_chunks(chunks))
            with self._lock:
                previous = self.collection
                with pending_path.open("w", encoding="utf-8") as file:
                    file.write(name)
                    file.flush()
                    os.fsync(file.fileno())
                pending_path.replace(self._active_path)
                self.collection = replacement
        except Exception:
            self._discard_collection(name)
            raise
        finally:
            pending_path.unlink(missing_ok=True)
        self._discard_collection(previous.name)

    def _discard_collection(self, name: str):
        try:
            self.client.delete_collection(name=name)
        except Exception:
            logger.exception("vector_collection_cleanup_failed", collection=name)

    @staticmethod
    def _sanitize_metadata(meta:dict)->dict:
        """
        Convert list/dict values to strings for ChromaDB compatibility.
        """
        clean={}
        for k,v in meta.items():
            if isinstance(v,list):
                clean[k]=",".join(str(i) for i in v)
            elif isinstance(v,dict):
                clean[k]=str(v)
            elif v is None:
                continue
            elif isinstance(v,(str,int,float,bool)):
                clean[k]=v
            else:
                clean[k]=str(v)
        return clean

    def search_semantic(self, query: str, n_results: int = 10) -> list[dict]:
        embedding = self.embedder.embed_query(query)
        with self._lock:
            results = self.collection.query(
                query_embeddings=[embedding], n_results=n_results,
                include=["documents", "metadatas", "distances"],
            )
        return self._format_results(results)

    def search_lexical(self, query: str, n_results: int = 10) -> list[dict]:
        terms = set(re.findall(r"\w+", query.casefold()))
        if not terms:
            return []

        def matches():
            page_size = 256
            for offset in range(0, self.collection.count(), page_size):
                batch = self.collection.get(limit=page_size, offset=offset, include=["documents", "metadatas"])
                for chunk_id, text, metadata in zip(batch["ids"], batch["documents"], batch["metadatas"]):
                    counts = Counter(re.findall(r"\w+", (text or "").casefold()))
                    coverage = sum(term in counts for term in terms)
                    if coverage:
                        yield coverage, sum(counts[term] for term in terms), {
                            "chunk_id": chunk_id, "text": text, "metadata": metadata or {},
                            "score": coverage / len(terms),
                        }

        with self._lock:
            ranked = nlargest(n_results, matches(), key=lambda match: match[:2])
        return [result for _, _, result in ranked]

    def count(self) -> int:
        with self._lock:
            return self.collection.count()

    def clear(self):
        self.rebuild(())

    @staticmethod
    def _format_results(raw:dict) -> list[dict]:
        out=[]
        if not raw or not raw.get("ids"):
            return out
        for i,cid in enumerate(raw["ids"][0]):
            out.append({
                "chunk_id":cid,
                "text":raw["documents"][0][i] if raw.get("documents") else "",
                "metadata":raw["metadatas"][0][i] if raw.get("metadatas") else {},
                "distance":raw["distances"][0][i] if raw.get("distances") else 0.0,
                "score":1.0 - (raw["distances"][0][i] if raw.get("distances") else 0.0),
                })
        return out
