import time
from collections.abc import Sequence

from backend.infra.inference import StorageManager
from backend.utils.pydantic_models import RetrievedEvidence
from backend.utils.utilities import run_llm
from backend.utils.logging import setup_logging,get_logger
from backend.config import Config

setup_logging()
logger=get_logger(__name__,service="extraction")

def retrieve_graph(question:str,
                   storage:StorageManager,
                   max_hops:int=Config.GRAPH_MAX_HOPS,
                   max_results:int=Config.GRAPH_MAX_RESULTS)->list[RetrievedEvidence]:
    
    """
    Retrieve evidence from the knowledge graph.
        1. Extract entity names from the question
        2. Find matching nodes in the graph
        3. Expand subgraph via multi-hop traversal
        4. Collect edges and connected nodes as evidence
    """

    t0=time.time()
    evidence:list[RetrievedEvidence]=[]

    # Extract key terms to search in graph
    entities=_extract_query_entities(question)

    for entity in entities:
        # Direct node match
        matches=storage.graph.find_nodes(entity)
        for match in matches[:5]:
            evidence.append(RetrievedEvidence(
                content=_format_node_evidence(match),
                source_type="graph",
                source_id=match.get("key",""),
                doc_id=match.get("source_doc_ids",[""])[0] if match.get("source_doc_ids") else None,
                score=match.get("confidence",0.7),
                metadata={"node_type":match.get("node_type",""),
                           "entity":match.get("name","")},))

            # Get connections
            conns=storage.graph.get_connections(match.get("name",""))
            for conn in conns[:10]:
                name = match.get("name", "")
                if conn.get("direction") == "in":
                    origin, destination = conn.get("source_name", conn.get("source", "?")), name
                else:
                    origin, destination = name, conn.get("target_name", conn.get("target", "?"))
                evidence.append(_relationship_evidence(storage, origin, destination, conn))

        # Multi-hop expansion for top match
        if matches:
            top_name=matches[0].get("name","")
            subgraph=storage.graph.multi_hop(top_name,max_hops=max_hops)
            for edge in subgraph.get("edges",[])[:max_results]:
                evidence.append(_relationship_evidence(
                    storage, edge.get("from", ""), edge.get("to", ""), edge,
                    hop="multi",
                ))


    elapsed=time.time()-t0
    logger.info("graph_retrieval_done",count=len(evidence),elapsed_ms=round(elapsed * 1000))
    unique = {}
    for item in evidence:
        unique.setdefault(_evidence_key(item), item)
    return list(unique.values())[:max_results]


def retrieve_vector(question:str,
                    storage:StorageManager,
                    n_results:int=10,
                    mode:str="semantic")->list[RetrievedEvidence]:
    """
    Retrieve evidence from vector store using semantic or lexical search.
    """
    t0=time.time()
    evidence:list[RetrievedEvidence]=[]

    if mode=="lexical":
        results=storage.vectors.search_lexical(question,n_results=n_results)
    else:
        results=storage.vectors.search_semantic(question,n_results=n_results)

    for r in results:
        evidence.append(RetrievedEvidence(
            content=r.get("text",""),
            source_type="vector",
            source_id=r.get("chunk_id",""),
            doc_id=r.get("metadata",{}).get("doc_id"),
            score=r.get("score",0.0),
            metadata=r.get("metadata",{}),
        ))

    elapsed=time.time()-t0
    logger.info("vector_retrieval_done",mode=mode,count=len(evidence),elapsed_ms=round(elapsed*1000))
    return evidence



def _evidence_key(evidence: RetrievedEvidence) -> tuple:
    if evidence.source_id:
        return evidence.source_type, evidence.source_id
    return evidence.source_type, evidence.doc_id, evidence.content


def merge_evidence(
    graph_results: list[RetrievedEvidence],
    vector_results: list[RetrievedEvidence],
    k: int = Config.RRF_K_PARAM,
    max_results: int = 15,
    *,
    lexical_results: Sequence[RetrievedEvidence] = (),
) -> list[RetrievedEvidence]:
    """Fuse independent rankings using stable evidence identity."""
    scores: dict[tuple, float] = {}
    items: dict[tuple, RetrievedEvidence] = {}
    for ranking in (graph_results, vector_results, lexical_results):
        seen = set()
        for rank, evidence in enumerate(ranking, start=1):
            key = _evidence_key(evidence)
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0.0) + 1 / (k + rank)
            items.setdefault(key, evidence)

    ranked = sorted(scores, key=scores.__getitem__, reverse=True)
    return [items[key].model_copy(update={"score": scores[key]}) for key in ranked[:max_results]]


def _extract_query_entities(question:str)->list[str]:
    """
    Extract potential entity names from a question using LLM.
    """
    prompt=(
        "Extract the key entity names (people, projects, tasks, topics, ticket IDs) "
        "from this question. Return ONLY a comma-separated list of names, nothing else.\n\n"
        f"Question: {question}\n\nEntities:"
    )
    
    raw=run_llm(prompt)
    if not raw:
        # Fallback: use significant words
        stop_words={"who", "what", "when", "where", "why", "how", "is", "are", "the",
                      "a", "an", "for", "to", "from", "in", "on", "at", "by", "with",
                      "this", "that", "it", "of", "and", "or", "all", "show", "find",
                      "which", "related", "connected", "responsible", "overdue",
                      "between", "about", "does", "do", "did", "was", "were",
                      "has", "have", "had", "been", "be", "will", "would", "could",
                      "should", "can", "may", "might", "must", "shall"}
        
        words=question.replace("?", "").replace(",", "").split()
        return [w for w in words if w.lower() not in stop_words and len(w) > 2]
    return [e.strip() for e in raw.split(",") if e.strip()]


def _format_node_evidence(node:dict)->str:
    """
    Format a graph node as readable evidence.
    """
    name=node.get("name","Unknown")
    ntype=node.get("node_type","")
    props=node.get("properties",{})
    parts=[f"[{ntype}] {name}"]
    if props:
        prop_strs=[f"{k}={v}" for k, v in props.items() if v]
        if prop_strs:
            parts.append(f"({', '.join(prop_strs)})")
    return " ".join(parts)


def _relationship_evidence(
    storage: StorageManager, source: str, target: str, edge: dict, **metadata
) -> RetrievedEvidence:
    edge_type = edge.get("edge_type", "RELATED_TO")

    def endpoint(name: str) -> dict:
        node = storage.graph.get_node(name) or {}
        return {
            "id": node.get("key", name.strip().lower()),
            "name": node.get("name", name),
            "type": node.get("node_type", "Unknown"),
        }

    return RetrievedEvidence(
        content=f"{source} --[{edge_type}]--> {target}",
        source_type="graph",
        source_id=edge.get("edge_id"),
        score=edge.get("confidence", 0.6),
        metadata={
            "edge_type": edge_type,
            "source_entity": endpoint(source),
            "target_entity": endpoint(target),
            "source_chunk_ids": edge.get("source_chunk_ids", []),
            "source_doc_ids": edge.get("source_doc_ids", []),
            **({"direction": edge["direction"]} if "direction" in edge else {}),
            **metadata,
        },
    )
