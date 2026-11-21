import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import networkx as nx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes import admin, graph, ingest, query, search
from backend.graph import generation, retrieval
from backend.infra.graph_store import GraphStore
from backend.infra.inference import StorageManager
from backend.infra.vector_store import VectorStore
from backend.utils import utilities
from backend.utils.pydantic_models import (
    EdgeType, ExtractionResult, GraphEdge, GraphNode, NodeType,
    QueryResponse, QueryRoute, RetrievedEvidence, TextChunk,
)


class MemoryMetadata:
    def __init__(self):
        self.docs = {}
        self.chunks = {}

    def insert_document(self, document):
        self.docs[document.doc_id] = document

    def insert_chunks(self, chunks):
        self.chunks.update((chunk.chunk_id, chunk) for chunk in chunks)

    def delete_documents(self, doc_ids):
        for doc_id in doc_ids:
            self.docs.pop(doc_id, None)
        self.chunks = {key: chunk for key, chunk in self.chunks.items() if chunk.doc_id not in doc_ids}

    def count_documents(self):
        return len(self.docs)

    def get_chunk_ids_for_docs(self, doc_ids):
        return {chunk.chunk_id for chunk in self.chunks.values() if chunk.doc_id in doc_ids}

    def iter_chunk_batches(self):
        for chunk in self.chunks.values():
            yield [chunk]


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.metadata = MemoryMetadata()
        self.enterContext(patch("backend.infra.inference.MetadataStore", return_value=self.metadata))
        self.enterContext(patch.object(ingest, "mlflow"))
        self.enterContext(patch.object(query, "mlflow"))
        self.storage = StorageManager(base_dir=self.directory)
        self.storage.vectors._embedder = Mock()
        self.storage.vectors._embedder.embed_documents.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]

        app = FastAPI()
        app.state.storage = self.storage
        for route in (ingest, query, admin, search, graph):
            app.include_router(route.router)
        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))

    def test_query_contract(self):
        with patch.object(query, "run_query_pipeline", return_value=QueryResponse(answer="Fixture answer")) as pipeline:
            response = self.client.post("/query", json={"question": "What changed?", "max_results": 5})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["answer"], "Fixture answer")
        self.assertEqual(pipeline.call_args.kwargs["max_results"], 5)

    def test_query_reports_model_outage_without_answer_or_citations(self):
        with patch.object(query, "run_query_pipeline", side_effect=utilities.ModelUnavailable("Model offline.")):
            response = self.client.post("/query", json={"question": "What changed?"})
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json(), {"detail": "Model offline."})

    def test_ingest_request_and_consecutive_retry(self):
        payload = {"doc_type": "document", "content": {"source_path": "fixture.txt", "body": "Atlas depends on Birch."}}
        first = self.client.post("/ingest", json=payload)
        second = self.client.post("/ingest", json=payload)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["doc_ids"], second.json()["doc_ids"])
        self.assertEqual(self.metadata.count_documents(), 1)
        self.assertEqual(self.storage.vectors.count(), 1)
        self.assertEqual(next(iter(self.metadata.docs.values())).metadata["source_path"], "fixture.txt")

    def test_ingested_graph_filters_edges_by_document_provenance(self):
        def extract(doc, chunks):
            return ExtractionResult(
                entities=[
                    GraphNode(name=name, node_type=NodeType.PROJECT, source_doc_ids=[doc.doc_id])
                    for name in ("Shared", doc.title)
                ],
                edges=[GraphEdge(source="Shared", target=doc.title, edge_type=EdgeType.DEPENDS_ON)],
            )

        with patch.object(ingest, "ETL_main", side_effect=extract):
            first = self.client.post("/ingest", json={"content": {"title": "First", "body": "First report."}})
            second = self.client.post("/ingest", json={"content": {"title": "Second", "body": "Second report."}})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        first_id = first.json()["doc_ids"][0]
        second_id = second.json()["doc_ids"][0]

        scoped = self.client.get("/graph/data", params=[("doc_id", first_id)]).json()
        self.assertEqual({node["name"] for node in scoped["nodes"]}, {"Shared", "First"})
        self.assertEqual(len(scoped["links"]), 1)
        self.assertEqual(scoped["links"][0]["source_doc_ids"], [first_id])

        batch = self.client.get("/graph/data", params=[("doc_id", first_id), ("doc_id", second_id)]).json()
        self.assertEqual({node["name"] for node in batch["nodes"]}, {"Shared", "First", "Second"})
        self.assertEqual(len(batch["links"]), 2)

    def test_ingest_rolls_back_a_partial_metadata_write(self):
        insert_chunks = self.metadata.insert_chunks

        def fail_after_insert(chunks):
            insert_chunks(chunks)
            raise RuntimeError("simulated Mongo write failure")

        payload = {"raw_text": "Atlas depends on Birch."}
        with patch.object(self.metadata, "insert_chunks", side_effect=fail_after_insert):
            failed = self.client.post("/ingest", json=payload)
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertFalse(self.metadata.docs)
        self.assertFalse(self.metadata.chunks)
        self.assertEqual(self.storage.vectors.count(), 0)
        self.assertFalse(self.storage.graph.committed_document_ids())
        self.assertFalse(self.storage._pending_ingest.exists())
        self.assertEqual(self.client.post("/ingest", json=payload).status_code, 200)

    def test_startup_recovers_uncommitted_ingest(self):
        self.storage.vectors.add_chunks([TextChunk(doc_id="interrupted", chunk_id="first", text="Atlas")])
        self.storage._pending_ingest.write_text(json.dumps({"documents": ["interrupted"], "chunks": ["first"]}))
        restarted = StorageManager(base_dir=self.directory)
        self.assertEqual(restarted.vectors.count(), 0)
        self.assertFalse(restarted._pending_ingest.exists())

    def test_startup_keeps_committed_ingest_with_journal_left_over(self):
        reply = self.client.post("/ingest", json={"raw_text": "Atlas"})
        self.assertEqual(reply.status_code, 200, reply.text)
        self.storage._pending_ingest.write_text(json.dumps({
            "documents": reply.json()["doc_ids"], "chunks": list(self.metadata.chunks),
        }))
        restarted = StorageManager(base_dir=self.directory)
        self.assertEqual(restarted.vectors.count(), 1)
        self.assertEqual(self.metadata.count_documents(), 1)
        self.assertFalse(restarted._pending_ingest.exists())

    def test_reindex_only_switches_after_all_batches_and_preserves_ids(self):
        for text in ("Atlas Service", "Birch Service"):
            self.assertEqual(self.client.post("/ingest", json={"raw_text": text}).status_code, 200)
        ids = set(self.metadata.chunks)
        previous = self.storage.vectors.collection
        with patch.object(
            self.storage.vectors._embedder, "embed_documents",
            side_effect=[[[1.0, 0.0]], RuntimeError("second batch failure")],
        ):
            self.assertGreaterEqual(self.client.post("/reindex").status_code, 500)
        self.assertEqual(self.storage.vectors.collection.name, previous.name)
        self.assertEqual(set(previous.get()["ids"]), ids)

        result = self.client.post("/reindex")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["chunks_indexed"], 2)
        reopened = VectorStore(str(Path(self.directory) / "chroma"))
        self.assertEqual(set(reopened.collection.get()["ids"]), ids)
        self.assertNotEqual(reopened.collection.name, previous.name)

    def test_lexical_search_matches_whole_words_without_embedding_query(self):
        chunks = [
            TextChunk(doc_id="atlas", chunk_id="matched", text="Atlas atlas release"),
            TextChunk(doc_id="notes", chunk_id="subword", text="Atlasian release"),
        ]
        self.storage.vectors.add_chunks(chunks)
        result = self.client.get("/search", params={"q": "ATLAS", "mode": "lexical"})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([item["source_id"] for item in result.json()["results"]], ["matched"])
        self.storage.vectors._embedder.embed_query.assert_not_called()


class GraphAndModelTests(unittest.TestCase):
    def test_retrieved_relationships_include_typed_endpoints_and_provenance(self):
        with TemporaryDirectory() as directory:
            graph = GraphStore(str(Path(directory) / "graph.json"))
            for name, kind in (("Dashboard", NodeType.PROJECT), ("Identity", NodeType.TOPIC), ("Migration", NodeType.TASK)):
                graph.add_node(GraphNode(name=name, node_type=kind))
            for source, target in (("Dashboard", "Identity"), ("Identity", "Migration")):
                graph.add_edge(GraphEdge(source=source, target=target, edge_type=EdgeType.DEPENDS_ON,
                                         source_chunk_ids=["source"], source_doc_ids=["document"]))

            with patch.object(retrieval, "_extract_query_entities", return_value=["Dashboard"]):
                items = retrieval.retrieve_graph("What blocks Dashboard?", SimpleNamespace(graph=graph))
            relationships = [item for item in items if "source_entity" in item.metadata]
            direct, multi_hop = relationships
            self.assertEqual(direct.metadata["source_entity"], {"id": "dashboard", "name": "Dashboard", "type": "Project"})
            self.assertEqual(direct.metadata["target_entity"], {"id": "identity", "name": "Identity", "type": "Topic"})
            self.assertEqual(direct.metadata["source_chunk_ids"], ["source"])
            self.assertEqual(direct.metadata["source_doc_ids"], ["document"])
            self.assertEqual(multi_hop.metadata["target_entity"]["type"], "Task")

            with patch.object(retrieval, "_extract_query_entities", return_value=["Migration"]):
                items = retrieval.retrieve_graph("What depends on Migration?", SimpleNamespace(graph=graph))
            incoming = next(item for item in items if item.metadata.get("direction") == "in")
            self.assertEqual(incoming.metadata["source_entity"]["name"], "Identity")
            self.assertEqual(incoming.metadata["target_entity"]["name"], "Migration")

    def test_answer_returns_the_same_numbered_context_seen_by_the_model(self):
        items = [RetrievedEvidence(content=f"Fact {index}", source_type="vector", source_id=f"source-{index}")
                 for index in range(1, 17)]
        with patch.object(generation, "run_llm", return_value="Answer [15]") as model:
            response = generation.generate_answer("Question", items, QueryRoute.HYBRID)
        prompt = model.call_args.args[0]
        self.assertIn("[15] (VECTOR:source-15) Fact 15", prompt)
        self.assertNotIn("Fact 16", prompt)
        self.assertEqual(response.evidence, items[:15])
        self.assertEqual([citation["reference"] for citation in response.citations], list(range(1, 16)))

    def test_legacy_graph_preserves_parallel_edges_and_provenance(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "graph.json"
            old = nx.DiGraph()
            old.add_edge("a", "b", edge_type="DEPENDS_ON", edge_id="original", source_chunk_ids=["one"])
            path.write_text(json.dumps(nx.node_link_data(old, edges="links")))

            graph = GraphStore(str(path))
            graph.add_edge(GraphEdge(source="a", target="b", edge_type=EdgeType.DEPENDS_ON, source_chunk_ids=["two"]))
            graph.add_edge(GraphEdge(source="a", target="b", edge_type=EdgeType.SUPPORTS, source_chunk_ids=["three"]))
            graph.persist()

            reopened = GraphStore(str(path))
            relations = {edge["edge_type"]: edge for edge in reopened.get_path_edges("a", "b")}
            self.assertEqual(set(relations), {"DEPENDS_ON", "SUPPORTS"})
            self.assertEqual(relations["DEPENDS_ON"]["edge_id"], "original")
            self.assertEqual(relations["DEPENDS_ON"]["source_chunk_ids"], ["one", "two"])
            self.assertEqual(len(reopened.multi_hop("a", 1)["edges"]), 2)

    def test_rrf_keeps_same_prefix_and_fuses_independent_rankings(self):
        prefix = "a" * 200
        one = RetrievedEvidence(content=prefix + " one", source_type="vector", source_id="one")
        two = RetrievedEvidence(content=prefix + " two", source_type="vector", source_id="two")
        ranked = retrieval.merge_evidence([], [one, two], lexical_results=[two])
        self.assertEqual([item.source_id for item in ranked], ["two", "one"])
        self.assertEqual(two.score, 0.0)

    def test_model_failure_is_retryable_and_generation_requires_a_model(self):
        model = Mock()
        model.invoke.side_effect = [TimeoutError("one-off"), SimpleNamespace(content="working")]
        utilities._cached_model.cache_clear()
        self.addCleanup(utilities._cached_model.cache_clear)
        with patch.object(utilities, "_llm", model):
            prompt = "Retry this prompt"
            self.assertEqual(utilities.run_llm(prompt), "")
            self.assertEqual(utilities.run_llm(prompt), "working")
            self.assertEqual(utilities.run_llm(prompt), "working")
            self.assertEqual(model.invoke.call_count, 2)

        with patch.object(utilities, "_llm", Mock(invoke=Mock(side_effect=TimeoutError()))):
            with self.assertRaises(utilities.ModelUnavailable):
                generation.generate_answer("Question", [RetrievedEvidence(content="Fact")], QueryRoute.HYBRID)
