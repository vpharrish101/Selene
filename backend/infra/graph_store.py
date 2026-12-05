from __future__ import annotations
import json
import os
import re
import unicodedata
from collections import defaultdict
from copy import copy, deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import structlog
import networkx as nx

from typing import Optional
from backend.utils.pydantic_models import ExtractionResult, GraphNode, GraphEdge

logger=structlog.get_logger(__name__)

class GraphStore:
    """
    In-memory directed graph backed by NetworkX,persisted to JSON.
    """

    def __init__(self,
                 persist_path:str="storage/graph.json"):
        self.persist_path=persist_path
        self.graph = nx.MultiDiGraph()
        self._load()
        self._names = defaultdict(set)
        for key, data in self.graph.nodes(data=True):
            self._index_names(key, data)

    def _load(self):
        if not os.path.exists(self.persist_path):
            return
        with open(self.persist_path, encoding="utf-8") as file:
            data = json.load(file)
        edge_field = "edges" if "edges" in data else "links"
        graph = nx.node_link_graph(data, directed=True, edges=edge_field)
        if graph.is_multigraph():
            self.graph = graph
        else:
            self.graph.add_nodes_from(graph.nodes(data=True))
            for source, target, edge in graph.edges(data=True):
                self.graph.add_edge(source, target, key=edge.get("edge_type", "Unknown"), **edge)
        logger.info("graph_loaded", nodes=self.graph.number_of_nodes(), edges=self.graph.number_of_edges())

    def persist(self):
        path = Path(self.persist_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = nx.node_link_data(self.graph, edges="edges")
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
        try:
            with temporary.open("w", encoding="utf-8") as file:
                json.dump(data, file, indent=2, default=str)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    @property
    def index_generation(self):
        return self.graph.graph.get("index_generation")

    def committed_document_ids(self) -> set[str]:
        return set(self.graph.graph.get("committed_document_ids", []))

    def apply_extractions(self, extractions: list[ExtractionResult], document_ids: list[str]):
        # Readers retain the current snapshot until the updated graph is durable.
        staged = copy(self)
        staged.graph = deepcopy(self.graph)
        staged._names = deepcopy(self._names)
        for document_id, extraction in zip(document_ids, extractions, strict=True):
            staged.add_extraction(extraction, document_id)
        staged.graph.graph["committed_document_ids"] = sorted(self.committed_document_ids().union(document_ids))
        self.publish(staged)

    def add_extraction(self, extraction: ExtractionResult, document_id: str):
        for node in extraction.entities:
            self.add_node(node)
        for edge in extraction.edges:
            self.add_edge(edge.model_copy(update={"source_doc_ids": [document_id]}))

    def empty_snapshot(self):
        staged = copy(self)
        staged.graph = nx.MultiDiGraph()
        staged._names = defaultdict(set)
        return staged

    def publish(self, staged):
        staged.persist()
        self.graph, self._names = staged.graph, staged._names

    def _index_names(self, key, data):
        for name in [data.get("name", key), *data.get("aliases", [])]:
            label = self._node_key(name)
            self._names[label].add(key)
            # Only inflect common work-entity nouns; preserve identifiers and people.
            if data.get("node_type") not in ("Person", "Organization", "Unknown"):
                plural = re.sub(r"\b(service|system|task|ticket|requirement)s?$", r"\1", label)
                if re.search(r"\b(service|system|task|ticket|requirement)$", plural):
                    self._names[plural].add(key)
                    self._names[plural + "s"].add(key)

    def _resolve(self, name, kind=None):
        norm = self._node_key(name)
        keys = self._names.get(norm, set())
        if kind:
            typed = [key for key in keys if self.graph.nodes[key].get("node_type") == kind]
            if len(typed) == 1:
                return typed[0]
        if len(keys) == 1:
            key = next(iter(keys))
            if not kind or self.graph.nodes[key].get("node_type", "Unknown") == "Unknown":
                return key
        if norm in self.graph and norm not in keys:
            return norm  # explicit qualified graph ID
        if keys:
            return f"{(kind or 'Unknown').lower()}::{norm}"
        return norm

    def add_node(self, node: GraphNode) -> str:
        aliases = node.properties.get("aliases", [])
        aliases = [a.strip() for a in aliases if isinstance(a, str) and a.strip()] if isinstance(aliases, list) else []
        key = self._resolve(node.name, node.node_type.value)
        alias_keys = {self._resolve(alias, node.node_type.value) for alias in aliases}
        matches = sorted(candidate for candidate in alias_keys if candidate in self.graph
                         and self.graph.nodes[candidate].get("node_type") == node.node_type.value)
        if key not in self.graph and matches:
            key = matches[0]
        for duplicate in matches:
            if duplicate != key:
                self._merge_alias(key, duplicate)

        if self.graph.has_node(key):
            existing=self.graph.nodes[key]
            existing["source_chunk_ids"] = list(dict.fromkeys(
                [*existing.get("source_chunk_ids", []), *node.source_chunk_ids]
            ))
            existing["source_doc_ids"] = list(dict.fromkeys(
                [*existing.get("source_doc_ids", []), *node.source_doc_ids]
            ))
            properties = existing.setdefault("properties", {})
            for field, value in node.properties.items():
                if field == "aliases" or value is None:
                    continue
                if field in properties and properties[field] != value:
                    # Keep conflicting observations available to the answer model.
                    values = existing.setdefault("property_variants", {}).setdefault(field, [properties[field]])
                    if value not in values:
                        values.append(value)
                else:
                    properties[field] = value
            if existing.get("node_type") == "Unknown":
                existing.update(node_type=node.node_type.value, node_id=node.node_id,
                                name=node.name, confidence=node.confidence)
            else:
                existing["confidence"] = max(existing.get("confidence", 0), node.confidence)
        else:
            self.graph.add_node(key,**{
                "node_id":node.node_id,
                "name":node.name,
                "node_type":node.node_type.value,
                "properties":{k: v for k, v in node.properties.items() if k != "aliases" and v is not None},
                "source_chunk_ids":list(node.source_chunk_ids),
                "source_doc_ids":list(node.source_doc_ids),
                "confidence":node.confidence,
                })
            
        data = self.graph.nodes[key]
        data["aliases"] = sorted(set([*data.get("aliases", []), *aliases, node.name]) - {data["name"]})
        self._index_names(key, data)
        return key

    def _merge_alias(self, key, duplicate):
        """Consolidate a previously indexed alias when a source explicitly equates the names."""
        old = self.graph.nodes[duplicate]
        node = self.graph.nodes[key]
        node["aliases"] = sorted(set([*node.get("aliases", []), *old.get("aliases", []),
                                      old.get("name", duplicate)]))
        for field in ("source_chunk_ids", "source_doc_ids"):
            node[field] = list(dict.fromkeys([*node.get(field, []), *old.get(field, [])]))
        node["confidence"] = max(node.get("confidence", 0), old.get("confidence", 0))
        props = node.setdefault("properties", {})
        variants = node.setdefault("property_variants", {})
        for field, value in old.get("properties", {}).items():
            props.setdefault(field, value)
            values = variants.get(field, [props[field]]).copy()
            for observed in [value, *old.get("property_variants", {}).get(field, [])]:
                if observed not in values:
                    values.append(observed)
            if len(values) > 1:
                variants[field] = values
        incident = list(self.graph.in_edges(duplicate, data=True)) + list(self.graph.out_edges(duplicate, data=True))
        self.graph.remove_node(duplicate)
        for keys in self._names.values():
            keys.discard(duplicate)
        for a, b, edge in incident:
            self._store_edge(key if a == duplicate else a, key if b == duplicate else b, edge)
        self._index_names(key, node)

    def get_node(self,name:str)->Optional[dict]:

        key = name if name in self.graph else self._resolve(name)
        if self.graph.has_node(key):
            return {**self.graph.nodes[key], "key": key}
        return None

    def find_nodes(self, pattern: str) -> list[dict]:
        term = self._node_key(pattern)
        if not term:
            return []
        exact = self._names.get(term)
        if exact:
            keys = sorted(exact)
        else:
            matches = {}
            for label, candidates in self._names.items():
                if term in label:
                    for key in candidates:
                        matches[key] = min(matches.get(key, len(label)), len(label))
            keys = sorted(matches, key=lambda key: (matches[key], key))
        return [{**self.graph.nodes[key], "key": key} for key in keys]

    def exact_keys(self, name):
        return self._names.get(self._node_key(name), set())

    def mentioned_nodes(self, question: str):
        text = " " + self._node_key(question) + " "
        spans = sorted((m.start(), -m.end(), keys)
                       for label, keys in self._names.items() if label
                       for m in re.finditer(r"(?<!\w)" + re.escape(label) + r"(?!\w)", text))
        result = set()
        last_end = 0
        for start, negative_end, keys in spans:
            if start >= last_end:
                result.update(keys)
                last_end = -negative_end
        return result

    def add_edge(self,edge:GraphEdge)->str:
        src_key = self._resolve(edge.source, edge.source_type.value if edge.source_type else None)
        tgt_key = self._resolve(edge.target, edge.target_type.value if edge.target_type else None)
        if not self.graph.has_node(src_key):
            self.graph.add_node(src_key,
                                name=edge.source,
                                node_type=edge.source_type.value if edge.source_type else "Unknown",
                                properties={},source_chunk_ids=[],source_doc_ids=[],confidence=0.5)
        if not self.graph.has_node(tgt_key):
            self.graph.add_node(tgt_key,
                                name=edge.target,
                                node_type=edge.target_type.value if edge.target_type else "Unknown",
                                properties={},source_chunk_ids=[],source_doc_ids=[],confidence=0.5)
            
        self._index_names(src_key, self.graph.nodes[src_key])
        self._index_names(tgt_key, self.graph.nodes[tgt_key])
        return self._store_edge(src_key, tgt_key, edge.model_dump(mode="json", exclude={"source", "target", "source_type", "target_type"}))

    def _store_edge(self, source, target, edge):
        relation = edge.get("edge_type", "Unknown")
        existing = self.graph.get_edge_data(source, target, relation, default={})
        data = {**edge, "edge_type": relation,
                "edge_id": existing.get("edge_id") or edge.get("edge_id") or str(uuid4()),
                "properties": {**existing.get("properties", {}), **edge.get("properties", {})},
                "confidence": max(existing.get("confidence", 0), edge.get("confidence", 0.5))}
        for field in ("source_chunk_ids", "source_doc_ids"):
            data[field] = list(dict.fromkeys([*existing.get(field, []), *edge.get(field, [])]))
        self.graph.add_edge(source, target, key=relation, **data)
        return data["edge_id"]

    def get_connections(self,name:str)->list[dict]:
        key = name if name in self.graph else self._resolve(name)
        graph = self.graph
        conns=[]
        if not graph.has_node(key):
            return conns
        
        for _,target,data in graph.out_edges(key,data=True):
            conns.append({"direction":"out",
                          "target":target,
                          "target_name":graph.nodes[target].get("name",target),**data})
            
        for source,_,data in graph.in_edges(key,data=True):
            conns.append({"direction":"in",
                          "source":source,
                          "source_name":graph.nodes[source].get("name",source),**data})
        return conns


    def path_result(self, source, target, edge_type=None):
        graph = self.graph
        # The API accepts graph IDs as well as display names.
        src = source if source in graph else self._resolve(source)
        dst = target if target in graph else self._resolve(target)
        if edge_type:
            graph_data = graph
            graph = nx.subgraph_view(graph, filter_edge=lambda a, b, k: graph_data[a][b][k].get("edge_type") == edge_type)
        try:
            ids = nx.shortest_path(graph, src, dst)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            ids = []
        names = [graph.nodes[n].get("name", n) for n in ids]
        edges = [{"from": graph.nodes[a].get("name", a), "to": graph.nodes[b].get("name", b), **edge}
                 for a, b in zip(ids, ids[1:]) for edge in graph[a][b].values()]
        return {"path_ids": ids, "path": names, "edges": edges, "exists": bool(ids)}

    def shortest_path(self, source, target):
        return self.path_result(source, target)["path"]

    def get_path_edges(self, source, target):
        return self.path_result(source, target)["edges"]

    def get_full_graph(
        self, doc_ids: set[str] | None = None, chunk_ids: set[str] | None = None
    ) -> dict:
        """Return a force-graph payload, optionally scoped to document provenance."""
        graph = self.graph
        chunks = chunk_ids or set()
        endpoints = set()
        links = []
        for source, target, data in graph.edges(data=True):
            if doc_ids is not None and not (
                doc_ids.intersection(data.get("source_doc_ids", []))
                or chunks.intersection(data.get("source_chunk_ids", []))
            ):
                continue
            endpoints.update((source, target))
            links.append({
                "source": source, "target": target,
                "type": data.get("edge_type", "Unknown"),
                **{key: value for key, value in data.items() if key != "edge_type"},
            })

        nodes = []
        for node_id, data in graph.nodes(data=True):
            if doc_ids is not None and node_id not in endpoints and not (
                doc_ids.intersection(data.get("source_doc_ids", []))
                or chunks.intersection(data.get("source_chunk_ids", []))
            ):
                continue
            nodes.append({
                "id": node_id, "name": data.get("name", node_id),
                "type": data.get("node_type", "Unknown").lower(),
                "importance": data.get("confidence", 0.5),
                **{key: value for key, value in data.items() if key not in {"name", "node_type", "confidence"}},
            })
        return {"nodes": nodes, "links": links}

    def multi_hop(self, name: str, max_hops: int = 2) -> dict:
        graph = self.graph
        key = name if name in graph else self._resolve(name)
        if not graph.has_node(key):
            return {"nodes": [], "edges": []}
        neighbors = graph.to_undirected(as_view=True)
        visited = nx.single_source_shortest_path_length(neighbors, key, cutoff=max_hops)
        return {
            "nodes": [{**graph.nodes[node], "key": node, "hops": distance} for node, distance in visited.items()],
            "edges": [
                {"from": graph.nodes[source].get("name", source),
                 "to": graph.nodes[target].get("name", target), **edge,
                 "hops": 1 + min(visited[source], visited[target])}
                for source, target, edge in graph.subgraph(visited).edges(data=True)
                if min(visited[source], visited[target]) < max_hops
            ],
        }

    def stats(self)->dict:
        graph = self.graph
        node_types:dict[str,int]={}
        for _,data in graph.nodes(data=True):
            nt=data.get("node_type","Unknown")
            node_types[nt]=node_types.get(nt,0)+1
        edge_types:dict[str,int]={}
        for _,_,data in graph.edges(data=True):
            et=data.get("edge_type","Unknown")
            edge_types[et]=edge_types.get(et,0)+1
        return {
            "total_nodes":graph.number_of_nodes(),
            "total_edges":graph.number_of_edges(),
            "node_type_counts":node_types,
            "edge_type_counts":edge_types,
            }

    def clear(self):
        generation = self.index_generation
        self.graph.clear()
        if generation:
            self.graph.graph["index_generation"] = generation
        self._names.clear()

    @staticmethod
    def _node_key(name:str) -> str:
        return " ".join(unicodedata.normalize("NFKC", name).casefold().split())
