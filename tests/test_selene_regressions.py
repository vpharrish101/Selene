import json
import os
from uuid import uuid4
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import networkx as nx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes import admin, debug, graph, ingest, query, search
from backend import ETL
from backend.graph import generation, retrieval
from backend.utils.extraction import chunk_text, normalize, type_detn
from backend.infra.graph_store import GraphStore
from backend.infra.inference import StorageManager
from backend.infra.vector_store import VectorStore
from backend.utils import utilities
from backend.utils.pydantic_models import (
    DocType, EdgeType, ExtractionResult, GraphEdge, GraphNode, NodeType,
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
        # Even short facts now go through extraction. Stub only the external model.
        self.enterContext(patch("backend.ETL.run_llm", side_effect=lambda prompt, **_: (
            '{"actions":[]}' if "Extract action items" in prompt else '{"entities":[],"relations":[]}')))

        self.storage = StorageManager(base_dir=self.directory)
        self.storage.vectors._embedder = Mock()
        self.storage.vectors._embedder.embed_documents.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]

        app = FastAPI()
        app.state.storage = self.storage
        for route in (ingest, query, admin, search, graph, debug):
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

    def test_ask_and_debug_keep_complete_two_hop_paths_under_competition(self):
        def store_edge(a, b, kind, source):
            self.storage.graph.add_edge(GraphEdge(source=a, target=b, edge_type=kind,
                                                  source_chunk_ids=[source], source_doc_ids=["doc-" + source]))

        store_edge("Old Dashboard", "Distraction", EdgeType.DEPENDS_ON, "stale")
        for idx in range(16):
            store_edge("Dashboard", f"Other {idx}", EdgeType.DEPENDS_ON, f"other-{idx}")
        store_edge("Dashboard", "Identity", EdgeType.DEPENDS_ON, "one")
        store_edge("Identity", "Migration", EdgeType.DEPENDS_ON, "two")
        store_edge("Migration", "Identity", EdgeType.RELATED_TO, "wrong")
        self.storage.vectors.add_chunks([TextChunk(doc_id="noise", text=f"Unrelated note {idx}")
                                        for idx in range(16)])
        self.storage.vectors._embedder.embed_query.return_value = [1.0, 0.0]
        question = "What does Dashboard depend on?"
        for route in QueryRoute:
            with self.subTest(route=route), patch("backend.graph.nodes.run_llm", return_value=route.value), \
                    patch.object(retrieval, "run_llm", return_value="Dashboard"), \
                    patch.object(generation, "run_llm", side_effect=[
                        "The chain is Dashboard, Identity, Migration " + ("[3]" if route == QueryRoute.VECTOR_FIRST else "[1]"),
                        '{"supported":true}']) as model:
                reply = self.client.post("/query", json={"question": question})
                debug_reply = self.client.get("/debug/retrieval", params={"q": question})
                self.assertEqual(reply.status_code, 200, reply.text)
                actual = reply.json()
                self.assertEqual(actual["evidence"], debug_reply.json()["merged_results"])
                self.assertEqual(len(actual["evidence"]), 10)
                cited = actual["evidence"][actual["citations"][0]["reference"] - 1]
                self.assertEqual([e["target_entity"]["name"] for e in cited["metadata"]["path"]],
                                 ["Identity", "Migration"])
                self.assertEqual(cited["metadata"]["source_chunk_ids"], ["one", "two"])
                self.assertIn(cited["content"], model.call_args_list[0].args[0])
                self.assertNotIn("Distraction", model.call_args_list[0].args[0])

    def test_metrics_outage_keeps_completed_answer(self):
        with patch.object(query, "run_query_pipeline", return_value=QueryResponse(answer="Ready")), \
                patch.object(query.mlflow, "start_run", side_effect=RuntimeError("offline")):
            result = self.client.post("/query", json={"question": "Ready?"})
        self.assertEqual(result.json()["answer"], "Ready")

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
            chain = next(item for item in items if item.metadata.get("hops") == 2)
            direct, multi_hop = chain.metadata["path"]
            self.assertEqual(direct["source_entity"], {"id": "dashboard", "name": "Dashboard", "type": "Project"})
            self.assertEqual(direct["target_entity"], {"id": "identity", "name": "Identity", "type": "Topic"})
            self.assertEqual(direct["source_chunk_ids"], ["source"])
            self.assertEqual(direct["source_doc_ids"], ["document"])
            self.assertEqual(multi_hop["target_entity"]["type"], "Task")

            with patch.object(retrieval, "_extract_query_entities", return_value=["Migration"]):
                items = retrieval.retrieve_graph("What depends on Migration?", SimpleNamespace(graph=graph))
            incoming = next(item.metadata["path"][0] for item in items if item.metadata.get("hops") == 2)
            self.assertEqual(incoming["source_entity"]["name"], "Identity")
            self.assertEqual(incoming["target_entity"]["name"], "Migration")

    def test_answer_returns_the_same_numbered_context_seen_by_the_model(self):
        items = [RetrievedEvidence(content=f"Fact {index}", source_type="vector", source_id=f"source-{index}")
                 for index in range(1, 17)]
        with patch.object(generation, "run_llm", side_effect=["Answer [15]", '{"supported": true}']) as model:
            response = generation.generate_answer("Question", items, QueryRoute.HYBRID)
        prompt = model.call_args_list[0].args[0]
        self.assertIn("[15] (VECTOR:source-15) Fact 15", prompt)
        self.assertIn("Fact 16", prompt)
        self.assertEqual(response.evidence, items)
        self.assertEqual([citation["reference"] for citation in response.citations], [15])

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

    def test_source_chunks_include_short_facts_and_the_tail_of_long_documents(self):
        doc = normalize({"body": ("x" * 24 + " ") * 498 + "Marker."}, DocType.DOCUMENT)
        chunks = chunk_text(doc, doc.doc_id)
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(max(map(lambda c: len(c.text), chunks)), 500)
        self.assertIn("Marker.", chunks[-1].text)
        short = TextChunk(doc_id=doc.doc_id, text="Birch depends on Elm.")
        def model(prompt, **kwargs):
            if "Extract action items" in prompt:
                return '{"actions":[]}'
            relations = [{"subject": "Birch", "predicate": "DEPENDS_ON", "object": "Elm"}] if short.text in prompt else []
            return json.dumps({"entities": [], "relations": relations})
        with patch.object(ETL, "run_llm", side_effect=model):
            result = ETL.ETL_main(doc, [chunks[0], short])
        self.assertEqual(result.edges[0].source_chunk_ids, [short.chunk_id])
        self.assertEqual(result.triples[0].source_chunk_id, short.chunk_id)

    def test_action_identity_and_calendar_and_meeting_sections(self):
        raw = {"title": "Cutover", "attendees": ["Judy"], "start_time": "April 20", "end_time": "April 21"}
        self.assertEqual(type_detn(raw), DocType.CALENDAR)
        event = normalize(raw, DocType.CALENDAR)
        nodes, edges = ETL.SR_extract(event)
        self.assertEqual(nodes[0].properties["start_time"], "April 20")
        self.assertEqual((edges[0].source, edges[0].target_type), ("Judy", NodeType.CALENDAR))
        self.assertIn("Attendees: Judy", chunk_text(event, event.doc_id)[0].text)
        meeting = normalize({"body": "Notes", "decisions": ["Approve cutover"]}, DocType.MEETING)
        self.assertEqual(sum("Approve cutover" in c.text for c in chunk_text(meeting, meeting.doc_id)), 1)
        prefix = "Perform the migration after the final build and then independently review "
        tasks = [prefix + "A", prefix + "B"]
        with patch.object(ETL, "run_llm", side_effect=['{"entities":[],"relations":[]}', json.dumps(
                {"actions": [{"action": name, "deadline": "Friday"} for name in tasks]})]):
            result = ETL.ETL_main(event, [TextChunk(doc_id=event.doc_id, text="Schedule")])
        self.assertEqual([n.name for n in result.entities if n.node_type == NodeType.TASK], tasks)
        self.assertEqual({e.source for e in result.edges if e.edge_type == EdgeType.DUE_ON}, set(tasks))

    def test_homonyms_aliases_conflicts_and_assignment_direction(self):
        with TemporaryDirectory() as directory:
            store = GraphStore(str(Path(directory) / "graph.json"))
            person = store.add_node(GraphNode(name="Mercury", node_type=NodeType.PERSON))
            project = store.add_node(GraphNode(name="Mercury", node_type=NodeType.PROJECT,
                                               properties={"aliases": ["M-1"], "status": "open"}))
            self.assertNotEqual(person, project)
            self.assertEqual(store.add_node(GraphNode(name="M-1", node_type=NodeType.PROJECT,
                                                       properties={"status": "blocked"})), project)
            store.add_node(GraphNode(name="Identity Services", node_type=NodeType.PROJECT))
            self.assertEqual(store.find_nodes("Identity Service")[0]["name"], "Identity Services")
            store.add_edge(GraphEdge(source="M-1", target="Mercury", target_type=NodeType.PERSON, edge_type=EdgeType.RELATED_TO))
            store.add_node(GraphNode(name="Wing", node_type=NodeType.PROJECT))
            store.add_edge(GraphEdge(source="Wing", target="Delivery", edge_type=EdgeType.DEPENDS_ON))
            store.add_node(GraphNode(name="Mercury", node_type=NodeType.PROJECT, properties={"aliases": ["Wing"]}))
            self.assertEqual(store.find_nodes("Wing")[0]["key"], project)
            self.assertEqual(store.shortest_path(project, "Delivery"), ["Mercury", "Delivery"])
            store.persist()
            store = GraphStore(store.persist_path)
            self.assertEqual(store.find_nodes("M-1")[0]["property_variants"]["status"], ["open", "blocked"])
            self.assertEqual(store.path_result(project, person)["path_ids"], [project, person])
            self.assertFalse(store.path_result(project, person, EdgeType.DEPENDS_ON)["exists"])
        chunk = TextChunk(doc_id="ticket", text="NG-1 is assigned to Alice.")
        data = {"entities": [{"name": "Alice", "type": "Person"}, {"name": "NG-1", "type": "Ticket"}],
                "relations": [{"subject": "Alice", "object": "NG-1", "predicate": "ASSIGNED_TO"}]}
        _, edges, triples = ETL._parse_entities(data, chunk)
        self.assertEqual((edges[0].source, edges[0].target), ("NG-1", "Alice"))
        self.assertEqual((triples[0].subject, triples[0].object), ("NG-1", "Alice"))

    def test_blocking_language_normalizes_to_a_directed_dependency(self):
        chunk = TextChunk(doc_id="release", text="Identity blocks Dashboard.")
        _, edges, triples = ETL._parse_entities({"entities": [], "relations": [
            {"subject": "Identity", "predicate": "blocks", "object": "Dashboard"}]}, chunk)
        self.assertEqual((edges[0].source, edges[0].edge_type, edges[0].target),
                         ("Dashboard", EdgeType.DEPENDS_ON, "Identity"))
        self.assertEqual(triples[0].subject, "Dashboard")

    def test_generation_checks_citations_and_selects_the_relevant_legacy_passage(self):
        item = RetrievedEvidence(content="Routine notes. " * 650 + "The cutover begins Friday.", source_type="vector")
        for answer, supported in (("Friday [99]", True), ("Friday without citations", True), ("Monday [1]", False)):
            with self.subTest(answer=answer), patch.object(generation, "run_llm", side_effect=[
                    answer, json.dumps({"supported": supported})]):
                result = generation.generate_answer("When is cutover?", [item], QueryRoute.HYBRID)
                self.assertFalse(result.citations)
                self.assertEqual(result.confidence, 0)
                self.assertIn("cutover begins Friday", result.evidence[0].content)
        with patch.object(generation, "run_llm", side_effect=["Friday [1, 2]", '{"supported":true}']):
            result = generation.generate_answer("When is cutover?", [item, RetrievedEvidence(content="Friday")], QueryRoute.HYBRID)
        self.assertEqual(result.answer, "Friday [1][2]")
        self.assertEqual([c["reference"] for c in result.citations], [1, 2])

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


@unittest.skipUnless(os.getenv("SELENE_TEST_MONGO_URI"), "Set SELENE_TEST_MONGO_URI for the Mongo/Chroma rebuild test")
class RebuildIntegrationTests(unittest.TestCase):
    def test_rebuild_rollback_publication_and_restart(self):
        from pymongo import MongoClient
        mongo_uri = os.environ["SELENE_TEST_MONGO_URI"]
        database = "selene_test_" + uuid4().hex
        client = self.enterContext(MongoClient(mongo_uri))
        self.addCleanup(client.drop_database, database)
        self.enterContext(patch.object(ingest, "mlflow"))
        directory = self.enterContext(TemporaryDirectory())
        storage = StorageManager(directory, mongo_uri, database)
        storage.vectors._embedder = Mock()
        storage.vectors._embedder.embed_documents.side_effect = lambda texts: [[1., 0.] for text in texts]
        app = FastAPI()
        app.state.storage = storage
        app.include_router(ingest.router)
        app.include_router(admin.router)
        api = self.enterContext(TestClient(app))
        short = "Birch depends on Elm."
        with patch.object(ETL, "run_llm", side_effect=lambda prompt, **_: (
            '{"actions":[]}' if "Extract action items" in prompt else
            '{"entities":[],"relations":[{"subject":"Birch","object":"Elm","predicate":"DEPENDS_ON"}]}')):
            response = api.post("/ingest", json={"raw_text": short})
            self.assertEqual(response.status_code, 200, response.text)
            short_id = response.json()["doc_ids"][0]
            old_chunk = storage.metadata.get_chunks_for_doc(short_id)[0]["chunk_id"]
            # Reproduce an oversized pre-upgrade chunk and an unrelated old graph edge.
            doc = normalize({"title": "Legacy", "body": ("Long passage. " * 630) + "tail marker"}, DocType.DOCUMENT)
            storage.metadata.insert_document(doc)
            legacy = TextChunk(doc_id=doc.doc_id, text=doc.body)
            storage.metadata.insert_chunks([legacy])
            storage.vectors.add_chunks([legacy])
            storage.graph.add_edge(GraphEdge(source="Stale", target="Fact", edge_type=EdgeType.RELATED_TO))
            storage.graph.persist()
            with patch("backend.infra.inference.ETL_main", side_effect=utilities.ModelUnavailable("offline")):
                self.assertEqual(api.post("/reindex?scope=all").status_code, 503)
            self.assertEqual(storage.metadata.count_chunks(), 2)
            self.assertTrue(storage.graph.get_node("Stale"))
            self.assertFalse(storage._pending_rebuild.exists())
            rebuilt = api.post("/reindex?scope=all")
            self.assertEqual(rebuilt.status_code, 200, rebuilt.text)
            self.assertGreater(rebuilt.json()["chunks_indexed"], 2)
            self.assertIsNone(storage.graph.get_node("Stale"))
            self.assertEqual(storage.graph.shortest_path("Birch", "Elm"), ["Birch", "Elm"])
            self.assertEqual(storage.metadata.get_chunks_for_doc(short_id)[0]["chunk_id"], old_chunk)
            self.assertIsNone(storage.metadata.get_chunk(legacy.chunk_id))
            self.assertEqual(api.post("/ingest", json={"raw_text": short}).json()["chunks_indexed"], 0)
            self.assertEqual(api.post("/reindex").status_code, 200)
            # Simulate process death after the new graph is durable and before cleanup.
            with patch.object(storage.vectors, "discard_index", side_effect=RuntimeError("interrupted")):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    api.post("/reindex?scope=all")
            self.assertTrue(storage._pending_rebuild.exists())
        reopened = StorageManager(directory, mongo_uri, database)
        self.assertFalse(reopened._pending_rebuild.exists())
        self.assertEqual(reopened.metadata.count_chunks(), reopened.vectors.count())
        self.assertEqual(reopened.graph.get_path_edges("Birch", "Elm")[0]["source_chunk_ids"],
                         storage.graph.get_path_edges("Birch", "Elm")[0]["source_chunk_ids"])
        self.assertEqual(reopened.metadata.count_documents(), 2)
