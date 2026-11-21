from __future__ import annotations
import json
import os
from copy import copy, deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile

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

    def committed_document_ids(self) -> set[str]:
        return set(self.graph.graph.get("committed_document_ids", []))

    def apply_extractions(self, extractions: list[ExtractionResult], document_ids: list[str]):
        # Readers retain the current snapshot until the updated graph is durable.
        staged = copy(self)
        staged.graph = deepcopy(self.graph)
        for document_id, extraction in zip(document_ids, extractions, strict=True):
            for node in extraction.entities:
                staged.add_node(node)
            for edge in extraction.edges:
                staged.add_edge(edge.model_copy(update={"source_doc_ids": [document_id]}))
        staged.graph.graph["committed_document_ids"] = sorted(self.committed_document_ids().union(document_ids))
        staged.persist()
        self.graph = staged.graph

    def add_node(self,node:GraphNode)->str:

        key=self._node_key(node.name)

        if self.graph.has_node(key):
            existing=self.graph.nodes[key]
            existing["source_chunk_ids"] = list(dict.fromkeys(
                [*existing.get("source_chunk_ids", []), *node.source_chunk_ids]
            ))
            existing["source_doc_ids"] = list(dict.fromkeys(
                [*existing.get("source_doc_ids", []), *node.source_doc_ids]
            ))
            existing["properties"] = {**existing.get("properties", {}), **node.properties}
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
                "properties":node.properties,
                "source_chunk_ids":list(node.source_chunk_ids),
                "source_doc_ids":list(node.source_doc_ids),
                "confidence":node.confidence,
                })
            
        return key

    def get_node(self,name:str)->Optional[dict]:

        key=self._node_key(name)
        if self.graph.has_node(key):
            return {**self.graph.nodes[key],"key":key}
        return None

    def find_nodes(self,pattern:str)->list[dict]:
        pattern_l=pattern.lower()
        results=[]
        for n,data in self.graph.nodes(data=True):
            if pattern_l in n.lower() or pattern_l in data.get("name","").lower():
                results.append({**data,"key":n})
        return results

    def add_edge(self,edge:GraphEdge)->str:
        src_key=self._node_key(edge.source)
        tgt_key=self._node_key(edge.target)
        if not self.graph.has_node(src_key):
            self.graph.add_node(src_key,
                                name=edge.source,
                                node_type="Unknown",
                                properties={},source_chunk_ids=[],source_doc_ids=[],confidence=0.5)
        if not self.graph.has_node(tgt_key):
            self.graph.add_node(tgt_key,
                                name=edge.target,
                                node_type="Unknown",
                                properties={},source_chunk_ids=[],source_doc_ids=[],confidence=0.5)
            
        relation = edge.edge_type.value
        existing = self.graph.get_edge_data(src_key, tgt_key, relation, default={})
        edge_id = existing.get("edge_id") or edge.edge_id
        source_chunks = list(dict.fromkeys([*existing.get("source_chunk_ids", []), *edge.source_chunk_ids]))
        self.graph.add_edge(
            src_key, tgt_key, key=relation, edge_id=edge_id, edge_type=relation,
            properties={**existing.get("properties", {}), **edge.properties},
            source_chunk_ids=source_chunks,
            source_doc_ids=list(dict.fromkeys([*existing.get("source_doc_ids", []), *edge.source_doc_ids])),
            confidence=max(existing.get("confidence", 0), edge.confidence),
        )
        return edge_id

    def get_connections(self,name:str)->list[dict]:
        key=self._node_key(name)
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


    def shortest_path(self,source:str,target:str)->list[str]:
        src_key=self._node_key(source)
        tgt_key=self._node_key(target)
        graph = self.graph
        try:
            path=nx.shortest_path(graph,src_key,tgt_key)
            return [graph.nodes[n].get("name",n) for n in path]
        except (nx.NetworkXNoPath,nx.NodeNotFound):
            return []


    def get_path_edges(self,source:str,target:str)->list[dict]:
        src_key=self._node_key(source)
        tgt_key=self._node_key(target)
        graph = self.graph
        try:
            path = nx.shortest_path(graph, src_key, tgt_key)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return []
        return [
            {"from": graph.nodes[start].get("name", start), "to": graph.nodes[end].get("name", end), **edge}
            for start, end in zip(path, path[1:])
            for edge in graph[start][end].values()
        ]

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
        key = self._node_key(name)
        if not graph.has_node(key):
            return {"nodes": [], "edges": []}
        neighbors = graph.to_undirected(as_view=True)
        visited = nx.single_source_shortest_path_length(neighbors, key, cutoff=max_hops)
        return {
            "nodes": [{**graph.nodes[node], "key": node} for node in visited],
            "edges": [
                {"from": graph.nodes[source].get("name", source),
                 "to": graph.nodes[target].get("name", target), **edge}
                for source, target, edge in graph.subgraph(visited).edges(data=True)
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
        self.graph.clear()

    @staticmethod
    def _node_key(name:str) -> str:
        return name.strip().lower()
