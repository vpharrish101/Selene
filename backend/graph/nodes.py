import time

from backend.utils.logging import setup_logging,get_logger
from backend.utils.utilities import run_llm
from backend.utils.prompts import Prompts
from backend.utils.pydantic_models import QueryRoute,QueryState,RetrievalDebug
from backend.graph.retrieval import merge_evidence
from backend.graph.generation import generate_answer
from backend.graph.retrieval import retrieve_graph,retrieve_vector

setup_logging()
logger=get_logger(__name__,service="graph.nodes")

def query_classfn(questions:str)->QueryRoute:
    t0=time.time()
    ans=run_llm(Prompts.GHV_CLASSIFICATION.format(question=questions))
    ans=ans.strip().lower().replace('"','').replace("'","")
    route=QueryRoute.HYBRID  
    if "graph_first" in ans:
        route=QueryRoute.GRAPH_FIRST
    elif "vector_first" in ans:
        route=QueryRoute.VECTOR_FIRST
    elif "hybrid" in ans:
        route=QueryRoute.HYBRID

    elapsed=time.time()-t0
    logger.info("query classified",route=route.value,elapsed_ms=round(elapsed*1000))
    return route

def classify_node(state:QueryState)->dict:
    """
    LangGraph node: classify the query into a retrieval route.
    """
    t=time.time()
    route=query_classfn(state["question"]) #type:ignore
    latency=_lat(state,"classify_ms",t)
    return {
        "route":route.value,
        "latency":latency
    }


def retrieve_node(state: QueryState) -> dict:
    storage = state["storage"]
    limit = state.get("max_results", 10)
    with storage.index_access.read():
        start = time.time()
        vectors = retrieve_vector(state["question"], storage, n_results=limit)
        latency = _lat(state, "vector_retrieval_ms", start)
        start = time.time()
        graph = retrieve_graph(state["question"], storage, max_results=limit, supporting_chunks=vectors)
        latency["graph_retrieval_ms"] = round((time.time() - start) * 1000)
    return {"graph_evidence": graph, "vector_evidence": vectors, "latency": latency}


def merge_node(state:QueryState)->dict:
    """
    LangGraph node: merge graph and vector evidence using RRF.
    """
    t=time.time()
    ev_g=state.get("graph_evidence",[])
    ev_v=state.get("vector_evidence",[])
    merged=merge_evidence(ev_g,
                          ev_v,
                          max_results=state.get("max_results",10),
                          route=QueryRoute(state["route"]))
    latency=_lat(state,"merge_ms",t)
    return {
        "merged_evidence":merged,
        "latency":latency
    }



def generate_node(state:QueryState)->dict:
    """
    LangGraph node: generate grounded answer from evidence.
    """
    t=time.time()
    merged=state.get("merged_evidence",[])
    route=QueryRoute(state.get("route","hybrid"))
    response=generate_answer(state["question"],merged,route)  #type:ignore
    latency=_lat(state,"generate_ms",t) 
    return {
        "response":response,
        "latency":latency
    }


def finish_node(state:QueryState)->dict:
    """
    Attach retrieval counts and timings to the generated answer.
    """
    response=state.get("response")
    if not response:
        return state  #type:ignore
    latency=dict(state.get("latency",{}))
    latency["total_ms"]=sum(v for k,v in latency.items() if k != "total_ms")
    
    if state.get("include_debug"):
        response.debug=RetrievalDebug(
            query_route=state.get("route",""),
            graph_results_count=len(state.get("graph_evidence",[])),
            vector_results_count=len(state.get("vector_evidence",[])),
            merged_count=len(state.get("merged_evidence",[])),
            latency_ms=latency,
        )
    return {
        "response":response,
        "latency":latency
    }

def _lat(state,key,t0):
    latency=dict(state.get("latency",{}))
    latency[key]=round((time.time()-t0)*1000)
    return latency




