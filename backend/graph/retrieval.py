import time
import re
from heapq import nlargest
from copy import copy
from collections.abc import Sequence

from backend.infra.inference import StorageManager
from backend.utils.pydantic_models import QueryRoute, RetrievedEvidence
from backend.utils.utilities import run_llm
from backend.utils.logging import setup_logging,get_logger
from backend.config import Config

setup_logging()
logger=get_logger(__name__,service="extraction")

def _dependency_direction(question):
    """Traversal direction relative to the named entity. DEPENDS_ON points to its prerequisite."""
    q = question.casefold()
    if not re.search(r"depend|prerequisite|block|downstream|upstream", q):
        return None
    if re.search(r"\b(?:what|who|which .+?) (?:does|do|did) .+? (?:depend|rely) on", q):
        return "out"
    if re.search(r"(?:what|which|who) (?:else )?(?:depends? on|relies on|is blocked by)|"
                 r"(?:which|what) [\w -]+ (?:depends? on|are blocked by)|what (?:does|would) .+ block|downstream|dependents", q):
        return "in"
    if re.search(r"what blocks|blocking|blocked|blockers?|what does .+ depend|prerequisite|dependencies of|upstream", q):
        return "out"
    return "either"


def _steps(graph, key):
    for a, b, data in graph.out_edges(key, data=True):
        yield b, "out", a, b, data
    for a, b, data in graph.in_edges(key, data=True):
        yield a, "in", a, b, data


def _rank_paths(graph, seed, seeds, terms, direction, predicates, chunks, max_hops):
    # Keep the strongest prefix to each vertex at each depth. Stored edge direction
    # is independent of traversal direction, including when following incoming edges.
    frontier = {seed: ((seed,), (), ())}
    for depth in range(1, max_hops + 1):
        layer = {}
        for vertices, steps, _ in frontier.values():
            for neighbor, walk, a, b, edge in _steps(graph, vertices[-1]):
                if neighbor in vertices:
                    continue
                relation = edge.get("edge_type", "RELATED_TO")
                if direction and (relation != "DEPENDS_ON" or direction not in (walk, "either")
                                  or (steps and walk != steps[0][2])):
                    continue
                path = (*steps, (a, b, walk, edge))
                names = (*vertices, neighbor)
                endpoint_terms = set(re.findall(r"\w+", graph.nodes[neighbor].get("name", neighbor).casefold()))
                relations = {e.get("edge_type") for _, _, _, e in path}
                support = max((chunks.get(cid, 0) for _, _, _, e in path for cid in e.get("source_chunk_ids", [])), default=0)
                confidence = min(e.get("confidence", 0.5) for _, _, _, e in path)
                # Prefer chains joining named endpoints, answering the requested
                # relationship, or backed by passages retrieved for this question.
                quality = (seeds[seed], int(seeds.get(neighbor, 0) >= 2),
                           len(predicates & relations), bool(direction and depth > 1),
                           len(terms & endpoint_terms), support, int("RELATED_TO" not in relations),
                           depth > 1 if not predicates else depth == 1,
                           confidence, -depth)
                stable = tuple((a, b, e.get("edge_type", "")) for a, b, _, e in path)
                rank = quality, stable
                if neighbor not in layer or rank > layer[neighbor][2]:
                    layer[neighbor] = names, path, rank
                # Direct parallel predicates are independently citable facts.
                yield rank, path
        frontier = layer
        if not frontier:
            break


def retrieve_graph(question: str, storage: StorageManager, max_hops: int = Config.GRAPH_MAX_HOPS,
                   max_results: int = Config.GRAPH_MAX_RESULTS, *,
                   supporting_chunks: Sequence[RetrievedEvidence] = ()) -> list[RetrievedEvidence]:
    store = copy(storage.graph)  # keep one published graph and name index throughout this query
    graph = store.graph
    literal = store.mentioned_nodes(question)
    seeds = dict.fromkeys(literal, 3)
    for phrase in _extract_query_entities(question):
        for match in store.find_nodes(phrase):
            key = match["key"]
            exact = key in store.exact_keys(phrase)
            strength = 3 if key in literal else 2 if exact else 1
            seeds[key] = max(seeds.get(key, 0), strength)
    chunks = {item.source_id: 1 / rank for rank, item in enumerate(supporting_chunks, 1)}
    if not seeds and chunks:
        # Use graph entities extracted from the passages the vector search located.
        for key, node in graph.nodes(data=True):
            support = max((chunks.get(cid, 0) for cid in node.get("source_chunk_ids", [])), default=0)
            if support:
                seeds[key] = support
    if not seeds or max_results < 1:
        return []
    terms = set(re.findall(r"\w+", question.casefold())) - {"the", "of", "a", "in", "on", "it", "to", "is"}
    direction = _dependency_direction(question)
    predicates = set()
    for expression, types in (
        (r"\b(own\w*|responsible)\b", {"OWNS", "RESPONSIBLE_FOR"}),
        (r"\bassign\w*\b", {"ASSIGNED_TO", "ACTION_ITEM_FOR"}),
        (r"\blead\w*\b", {"LEADS"}), (r"\breport\w*\b", {"REPORTED_BY"}),
    ):
        if re.search(expression, question, re.I):
            predicates.update(types)
    if direction and predicates:
        predicates.add("DEPENDS_ON")
        direction = None  # e.g. "Who owns the dependency blocking Dashboard?"
    if re.search(r"\b(direct|immediate|one[- ]hop|1[- ]hop)\b", question, re.I):
        max_hops = min(1, max_hops)
    candidates = {}
    for seed in sorted(seeds):
        paths = _rank_paths(graph, seed, seeds, terms, direction, predicates, chunks, max_hops)
        for rank, path in nlargest(max_results, paths, key=lambda item: item[0]):
            steps = [_edge_metadata(graph, a, b, walk, edge) for a, b, walk, edge in path]
            # Reverse walks between two named seeds cite the same relationship chain.
            ids = tuple(step["edge_id"] for step in steps)
            key = min(ids, ids[::-1])
            if key in candidates and candidates[key][0] >= rank:
                continue
            content = "\n".join(f"{step['source_entity']['name']} --[{step['edge_type']}]--> {step['target_entity']['name']}"
                                for step in steps)
            chunks = list(dict.fromkeys(cid for step in steps for cid in step["source_chunk_ids"]))
            docs = list(dict.fromkeys(doc for step in steps for doc in step["source_doc_ids"]))
            metadata = dict(steps[0]) if len(steps) == 1 else {"path": steps}
            metadata.update(hops=len(steps), source_chunk_ids=chunks, source_doc_ids=docs)
            candidates[key] = rank, RetrievedEvidence(
                content=content, source_type="graph", source_id=ids[0] if len(ids) == 1 else "path:" + "/".join(key),
                doc_id=docs[0] if len(docs) == 1 else None, metadata=metadata,
                score=min(step["confidence"] for step in steps))
        node = graph.nodes[seed]
        rank = ((seeds[seed], 0, 0, False, 0, 0, 0, 0, node.get("confidence", 0.5), 0), ())
        docs = node.get("source_doc_ids", [])
        candidates[("node", seed)] = rank, RetrievedEvidence(
            content=_format_node_evidence(node), source_type="graph", source_id=seed,
            doc_id=docs[0] if len(docs) == 1 else None, score=node.get("confidence", 0.5),
            metadata={"entity": node.get("name", seed), "node_type": node.get("node_type", "Unknown"),
                      "source_doc_ids": docs, "source_chunk_ids": node.get("source_chunk_ids", [])})
    # A selected chain already represents each constituent edge.
    selected = []
    covered = set()
    for _, item in sorted(candidates.values(), key=lambda pair: pair[0], reverse=True):
        if item.source_id in covered:
            continue
        selected.append(item)
        covered.update(step["edge_id"] for step in item.metadata.get("path", []))
        if len(selected) == max_results:
            break
    return selected


def _edge_metadata(graph, a, b, walk, edge):
    def endpoint(key):
        data = graph.nodes[key]
        return {"id": key, "name": data.get("name", key), "type": data.get("node_type", "Unknown")}
    relation = edge.get("edge_type", "RELATED_TO")
    return {"edge_id": edge.get("edge_id") or f"{a}/{relation}/{b}", "edge_type": relation,
            "source_entity": endpoint(a), "target_entity": endpoint(b), "direction": walk,
            "source_chunk_ids": edge.get("source_chunk_ids", []), "source_doc_ids": edge.get("source_doc_ids", []),
            "confidence": edge.get("confidence", 0.5)}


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
    route: QueryRoute = QueryRoute.HYBRID,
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
    if graph_results and (vector_results or lexical_results):
        graphs = [key for key in ranked if items[key].source_type == "graph"]
        texts = [key for key in ranked if items[key].source_type != "graph"]
        graphs, texts = iter(graphs), iter(texts)
        pattern = {
            QueryRoute.GRAPH_FIRST: (graphs, graphs, texts),
            QueryRoute.VECTOR_FIRST: (texts, texts, graphs),
            QueryRoute.HYBRID: (graphs, texts),
        }[route]
        # Keep each source's fused ranking, giving the preferred source more slots.
        ranked = []
        while len(ranked) < len(items):
            for queue in pattern:
                key = next(queue, None)
                if key is not None:
                    ranked.append(key)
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
    props={**node.get("properties", {}), **node.get("property_variants", {})}
    parts=[f"[{ntype}] {name}"]
    if props:
        prop_strs=[f"{k}={v}" for k, v in props.items() if v]
        if prop_strs:
            parts.append(f"({', '.join(prop_strs)})")
    return " ".join(parts)
