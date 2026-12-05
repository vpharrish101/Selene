import time

from backend.utils.logging import setup_logging,get_logger
from backend.utils.utilities import ModelUnavailable, run_llm,extract_json
from backend.utils.prompts import Prompts
from backend.utils.pydantic_models import TextChunk,GraphNode,GraphEdge,ExtractedTriple,NodeType,EdgeType,ExtractedAction,UnifiedDocument,DocType,ExtractionResult
from backend.config import Config

setup_logging()
logger=get_logger(__name__,service="extraction")


def ER_extract(chunk:TextChunk,
               retries:int=Config.ETL_RETRIES)->tuple[list[GraphNode],list[GraphEdge],list[ExtractedTriple]]:
    
    prompt=Prompts.ENTITY_EXTRACTION.format(text=chunk.text)
    last_error = None
    for attempt in range(retries + 1):
        try:
            raw = run_llm(prompt, required=True, cache=False)
            parsed = extract_json(raw)
            if not isinstance(parsed, dict) or not all(
                isinstance(parsed.get(key), list) for key in ("entities", "relations")
            ):
                raise ValueError("Expected entities and relations lists")
            return _parse_entities(parsed, chunk)
        except (ModelUnavailable, TypeError, AttributeError, ValueError) as exc:
            last_error = exc
            logger.warning("extraction_failed", attempt=attempt + 1, chunk_id=chunk.chunk_id)
    raise ModelUnavailable("Entity extraction failed after retrying.") from last_error


# Endpoint constraints for predicates with an unambiguous role on each side.
_ROLES = {
    EdgeType.ASSIGNED_TO: ({NodeType.TICKET, NodeType.TASK}, {NodeType.PERSON}),
    EdgeType.ACTION_ITEM_FOR: ({NodeType.TASK}, {NodeType.PERSON}),
    EdgeType.REPORTED_BY: ({NodeType.TICKET}, {NodeType.PERSON}),
    EdgeType.PARTICIPATED_IN: ({NodeType.PERSON}, {NodeType.MEETING, NodeType.CALENDAR}),
    **{relation: ({NodeType.EMAIL}, {NodeType.PERSON})
       for relation in (EdgeType.SENT_BY, EdgeType.SENT_TO, EdgeType.CC_TO)},
}


def _type_endpoints(nodes: list[GraphNode], edges: list[GraphEdge]):
    types = {}
    for node in nodes:
        types.setdefault(node.name.strip().casefold(), set()).add(node.node_type)
    for edge in edges:
        source = types.get(edge.source.casefold(), set())
        target = types.get(edge.target.casefold(), set())
        if edge.edge_type in _ROLES:
            left, right = _ROLES[edge.edge_type]
            if source & right and target & left and not (source & left and target & right):
                edge.source, edge.target = edge.target, edge.source
                source, target = target, source
            if (source and not source & left) or (target and not target & right):
                raise ValueError(f"Incompatible endpoint types for {edge.edge_type.value}")
            source, target = (source or left) & left, (target or right) & right
        if len(source) == 1:
            edge.source_type = next(iter(source))
        if len(target) == 1:
            edge.target_type = next(iter(target))


def _parse_entities(parsed: dict, chunk: TextChunk):
    nodes: list[GraphNode] = []
    edges: list[GraphEdge] = []
    triples: list[ExtractedTriple] = []

    for entity in parsed["entities"]:
        if not isinstance(entity,dict) or "name" not in entity:
            raise ValueError("Extracted entity is missing its name")
        nt=_map_node_type(entity.get("type","Topic"))
        nodes.append(
            GraphNode(
                name=entity["name"],
                node_type=nt,
                properties=entity.get("properties", {}),
                source_chunk_ids=[chunk.chunk_id],
                source_doc_ids=[chunk.doc_id],
                confidence=entity.get("confidence", Config.EXTRACTION_CONFIDENCE),
            )
        )

    for rel in parsed["relations"]:
        if not isinstance(rel, dict) or "subject" not in rel or "object" not in rel:
            raise ValueError("Extracted relation needs a subject and object")
        predicate = str(rel.get("predicate", "RELATED_TO")).strip().upper().replace(" ", "_")
        source, target = rel["subject"], rel["object"]
        if predicate in {"BLOCKS", "PREREQUISITE_FOR", "DEPENDENCY_OF"}:
            source, target = target, source
            predicate = "DEPENDS_ON"
        elif predicate in {"BLOCKED_BY", "IS_BLOCKED_BY", "REQUIRES"}:
            predicate = "DEPENDS_ON"
        et = _map_edge_type(predicate)
        conf=float(rel.get("confidence",Config.EXTRACTION_CONFIDENCE))
        edges.append(GraphEdge(
            source=source,
            target=target,
            edge_type=et,
            source_chunk_ids=[chunk.chunk_id],
            confidence=conf,
        ))
    _type_endpoints(nodes, edges)
    for edge in edges:
        triples.append(ExtractedTriple(subject=edge.source, predicate=edge.edge_type.value, object=edge.target,
                                       confidence=edge.confidence, source_chunk_id=chunk.chunk_id,
                                       source_doc_id=chunk.doc_id))
    return nodes,edges,triples


def Action_extract(chunk:TextChunk)->list[ExtractedAction]:
    """
    Extract action items and deadlines from chunk blobs.
    """
    prompt=Prompts.ACTION_EXTRACTION.format(text=chunk.text)
    last_error = None
    for attempt in range(Config.ETL_RETRIES + 1):
        try:
            parsed = extract_json(run_llm(prompt, required=True, cache=False))
            if not isinstance(parsed, dict) or not isinstance(parsed.get("actions"), list):
                raise ValueError("Expected an actions list")
            return [ExtractedAction.model_validate({**act, "source_chunk_id": chunk.chunk_id})
                    for act in parsed["actions"]]
        except (ModelUnavailable, TypeError, ValueError) as exc:
            last_error = exc
            logger.warning("action_extraction_failed", attempt=attempt + 1, chunk_id=chunk.chunk_id)
    raise ModelUnavailable("Action extraction failed after retrying.") from last_error


def SR_extract(doc:UnifiedDocument)->tuple[list[GraphNode],list[GraphEdge]]:
    """
    Extract graph nodes/edges directly from document metadata w/o llm.
    """
    nodes:list[GraphNode]=[]
    edges:list[GraphEdge]=[]
    meta=doc.metadata
    if doc.doc_type==DocType.EMAIL:
        # Document node
        nodes.append(GraphNode(name=doc.title or doc.doc_id,
                                node_type=NodeType.EMAIL,
                                source_doc_ids=[doc.doc_id]))
        email_name=doc.title or doc.doc_id

        # Sender
        if meta.get("sender"):
            nodes.append(GraphNode(name=meta["sender"],
                                    node_type=NodeType.PERSON,
                                    source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=email_name,
                                    target=meta["sender"],
                                    edge_type=EdgeType.SENT_BY,
                                    source_chunk_ids=[],
                                    confidence=1.0))
                        
        # Recipients
        for r in meta.get("recipients",[]):
            nodes.append(GraphNode(name=r, 
                                    node_type=NodeType.PERSON,
                                    source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=email_name, 
                                    target=r,
                                    edge_type=EdgeType.SENT_TO, 
                                    confidence=1.0))
            
        # CC
        for c in meta.get("cc",[]):
            nodes.append(GraphNode(name=c, 
                                    node_type=NodeType.PERSON,
                                    source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=email_name, 
                                    target=c,
                                    edge_type=EdgeType.CC_TO, 
                                    confidence=1.0))
            
    elif doc.doc_type in (DocType.MEETING, DocType.CALENDAR):
        nodes.append(GraphNode(name=doc.title or doc.doc_id,
                                node_type=NodeType.CALENDAR if doc.doc_type == DocType.CALENDAR else NodeType.MEETING,
                                properties={k: meta[k] for k in ("start_time", "end_time", "location", "organizer") if meta.get(k)},
                                source_doc_ids=[doc.doc_id]))
        meeting_name=doc.title or doc.doc_id
        for p in meta.get("attendees", meta.get("participants", [])):
            nodes.append(GraphNode(name=p,
                                    node_type=NodeType.PERSON,
                                    source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=p,
                                    target=meeting_name,
                                    edge_type=EdgeType.PARTICIPATED_IN, 
                                    confidence=1.0))

    elif doc.doc_type==DocType.TICKET:
        ticket_name=meta.get("ticket_id") or doc.title or doc.doc_id
        nodes.append(GraphNode(name=ticket_name, 
                                node_type=NodeType.TICKET,
                                properties={"status":meta.get("status"),
                                            "priority":meta.get("priority"),
                                            "due_at":meta.get("due_at")},
                                source_doc_ids=[doc.doc_id]))
        
        if meta.get("reporter"):
            nodes.append(GraphNode(name=meta["reporter"], 
                                    node_type=NodeType.PERSON,
                                    source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=ticket_name,
                                    target=meta["reporter"],
                                    edge_type=EdgeType.REPORTED_BY, 
                                    confidence=1.0))
            
        if meta.get("assignee"):
            nodes.append(GraphNode(name=meta["assignee"],
                                    node_type=NodeType.PERSON,
                                    source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=ticket_name, 
                                    target=meta["assignee"],
                                    edge_type=EdgeType.ASSIGNED_TO, 
                                    confidence=1.0))
            
        if meta.get("due_at"): 
            dl_name = f"Deadline:{meta['due_at']}"
            nodes.append(GraphNode(name=dl_name, 
                                   node_type=NodeType.DEADLINE,
                                   properties={"date": meta["due_at"]},
                                   source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=ticket_name, 
                                   target=dl_name,
                                   edge_type=EdgeType.DUE_ON,
                                   confidence=1.0))

    elif doc.doc_type == DocType.DOCUMENT:
        nodes.append(GraphNode(name=doc.title or doc.doc_id,
                               node_type=NodeType.DOCUMENT,
                               source_doc_ids=[doc.doc_id]))
        if doc.author:
            nodes.append(GraphNode(name=doc.author, 
                                   node_type=NodeType.PERSON,
                                   source_doc_ids=[doc.doc_id]))
            edges.append(GraphEdge(source=doc.author, 
                                   target=doc.title or doc.doc_id,
                                   edge_type=EdgeType.OWNS, 
                                   confidence=1.0))

    _type_endpoints(nodes, edges)
    return nodes,edges
    

def ETL_main(doc:UnifiedDocument,
             chunks:list[TextChunk])->ExtractionResult:
    """
    Run the complete extraction pipeline on a document and its chunks.
    """
    t0=time.time()

    nodes:list[GraphNode]=[]
    edges:list[GraphEdge]=[]
    triples:list[ExtractedTriple]=[]
    actions:list[ExtractedAction]=[]
    
    #1. Manual/Syntactic E/N (edge/node) extraction
    struct_nodes,struct_edges=SR_extract(doc)
    nodes.extend(struct_nodes)
    edges.extend(struct_edges)

    for chunk in chunks:
        if not chunk.text.strip():
            continue
        s_node,s_edge,s_triple=ER_extract(chunk)
        s_action=Action_extract(chunk)

        nodes.extend(s_node)
        edges.extend(s_edge)
        triples.extend(s_triple)
        actions.extend(s_action)

        for action in s_action:
            task = GraphNode(name=action.action, node_type=NodeType.TASK,
                             properties={"deadline": action.deadline} if action.deadline else {},
                             source_chunk_ids=[chunk.chunk_id], source_doc_ids=[doc.doc_id])
            nodes.append(task)
            if action.assignee:
                nodes.append(GraphNode(name=action.assignee, node_type=NodeType.PERSON,
                                       source_chunk_ids=[chunk.chunk_id], source_doc_ids=[doc.doc_id]))
                edges.append(GraphEdge(source=task.name, source_type=NodeType.TASK,
                                       target=action.assignee, target_type=NodeType.PERSON,
                                       edge_type=EdgeType.ACTION_ITEM_FOR, source_chunk_ids=[chunk.chunk_id]))
            if action.deadline:
                deadline = f"Deadline:{action.deadline}"
                nodes.append(GraphNode(name=deadline, node_type=NodeType.DEADLINE,
                                       properties={"date": action.deadline},
                                       source_chunk_ids=[chunk.chunk_id], source_doc_ids=[doc.doc_id]))
                edges.append(GraphEdge(source=task.name, source_type=NodeType.TASK,
                                       target=deadline, target_type=NodeType.DEADLINE,
                                       edge_type=EdgeType.DUE_ON, source_chunk_ids=[chunk.chunk_id]))
    elapsed=time.time()-t0
    logger.info("Pipeline extracted", 
                doc_id=doc.doc_id,
                entities=len(nodes), 
                edges=len(edges),
                actions=len(actions), 
                elapsed_ms=round(elapsed*1000))
    
    return ExtractionResult(
        entities=nodes,
        edges=edges,
        actions=actions,
        triples=triples
    )



def _map_node_type(raw:str)->NodeType:
    mapping={v.value.lower(): v for v in NodeType}
    return mapping.get(raw.strip().lower(),NodeType.TOPIC)

def _map_edge_type(raw:str)->EdgeType:
    mapping={v.value.lower(): v for v in EdgeType}
    return mapping.get(raw.strip().lower().replace(" ","_"),EdgeType.RELATED_TO)

    