from langgraph.graph import StateGraph, END
from backend.utils.pydantic_models import QueryState
from backend.graph.nodes import classify_node, retrieve_node, merge_node, generate_node, finish_node


def build_query_graph(*, retrieval_only=False):
    graph = StateGraph(QueryState)
    stages = [
        ("classify", classify_node),
        ("retrieve", retrieve_node),
        ("merge", merge_node),
    ]
    if not retrieval_only:
        stages.extend([("generate", generate_node), ("finish", finish_node)])
    graph.set_entry_point(stages[0][0])
    for index, (name, handler) in enumerate(stages):
        graph.add_node(name, handler)
        graph.add_edge(name, stages[index + 1][0] if index + 1 < len(stages) else END)
    return graph.compile()


query_pipeline = build_query_graph()
retrieval_pipeline = build_query_graph(retrieval_only=True)
