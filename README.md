# Selene

What it is: A hybrid retrieval system combining graph-based search and semantic vector search, to extract and query data from documents and knowledge graphs.

What it does: It extracts entities and relationships from documents/emails/support tickets (or any data) , stores them in a graph + vector database, and answers coss-domain queries (by referencing both relationships and meanings).

What's unique: Selene is tuned particularly to answer dependency, ownership, and cross-document reasoning queries (e.g., “What is blocking X?” or “How does A affect B?”) with a strictrer structure enforced by PyDantic schemas. Selene does this by constructing a deterministic, schema-driven graph and uses it for reliable multi-hop relationship reasoning. 



***

## Architecture: -
<img width="711" height="530" alt="image" src="https://github.com/user-attachments/assets/0305bf2d-2e02-46e6-b1c3-3de4534aea67" />

___

# Structure Dynamics: -

```


The reason I engineered this hybrid retrieval architecture: -

  1. The LLM extraction layer transforms unstructured documents into structured entities and typed relationships, enabling the system
     to operate on explicit knowledge instead of raw text.
  2. The knowledge graph encodes relational structure (e.g., ownership, dependencies, participation), allowing deterministic reasoning
     over how entities are connected.
  3. The vector store captures semantic context from text using embeddings, enabling retrieval based on meaning rather than exact matches.
  4. LangGraph classifies each question and gives graph evidence, document passages, or both priority in the answer context.
  5. Fusion ranks evidence within each source and allocates slots by query intent. A connected graph path occupies one slot.
  6. The answer generation step uses the LLM over retrieved evidence, producing grounded responses with explicit citations and confidence signals.
  7. The result is a unified reasoning system where structure (graph), semantics (vector), and extracted knowledge (LLM) are jointly
     leveraged to answer complex, multi-hop queries.
```
<br>

</br>

## Features: -

- **Hybrid Graph + Vector Retrieval**  
  Combines knowledge graph traversal (NetworkX) with semantic search (ChromaDB embeddings) for both relational and contextual queries.

- **LLM-Based Structured Extraction**  
  Uses a local LLM (Ollama) to convert raw text into entities, typed relationships, and actions via strict JSON schemas.

- **Deterministic + LLM Hybrid Graph Construction**  
  Builds a reliable “skeleton” graph using Pydantic-validated schemas and metadata parsing, before augmenting it with LLM-extracted semantics to reduce              hallucinated relationships.
  
- **Relationship-Grounded Answer Generation**  
  Constrains LLM generation using graph edges as factual signals, ensuring answers are derived from explicit relationships rather than pure text similarity.

- **Operational Graph Topology (Not Just Knowledge)**  
  Encodes workflows, tasks, deadlines, and dependencies directly into the graph structure (NetworkX), enabling queries around blockers, ownership, and risk.

- **Query-Aware Retrieval Routing (Graph-First Bias)**  
  Uses LangGraph to classify queries and allocate evidence slots to graph paths and document passages according to intent.

- **Modality-Agnostic Evidence Normalization**  
  Normalizes graph edges and vector-retrieved chunks into a unified `RetrievedEvidence` schema (Pydantic), enabling cross-modal comparison.

- **Algorithmic Fusion via RRF (Pre-LLM)**  
  Applies Reciprocal Rank Fusion (RRF) to merge graph and vector evidence before LLM generation, avoiding prompt-level heuristics.
<br>

</br>

## UI Snips: -
### 1. Constructed Knowledge Graph: -
<img width="1916" height="1026" alt="image" src="https://github.com/user-attachments/assets/7cd797db-7ba4-4db7-9757-9745e968e408" />

<img width="1919" height="1010" alt="image" src="https://github.com/user-attachments/assets/9f2ee594-c212-4857-9803-39c50f4f213e" />
<sub>P.S Selecting one node will highlight all the connected nodes.</sub> 
<br>

</br>

### 2. Main query interface: -
<img width="1705" height="1018" alt="image" src="https://github.com/user-attachments/assets/675020c6-289d-44ec-8ef6-6c48ae5d64cb" />
Use **Ask** for questions and citations. Add files or paste source text on **Ingest**. Open the import's graph from its receipt, or choose **Graph atlas** to explore the whole library. **Library stats** opens in a drawer, and **More tools** opens access to Diagnostics.
<br>

</br>

### 3. Service endpoints: -
<img width="1919" height="1041" alt="image" src="https://github.com/user-attachments/assets/9f276075-8388-4441-a585-5f84a1e03333" />


## API Endpoints: -

- `GET /health` - Backend health check
- `POST /ingest` - Ingest raw documents (emails, tickets, meetings, calendar events, text)
- `POST /query` - Hybrid graph + vector query (main RAG endpoint)
- `GET /search?q=query` - Semantic / lexical / hybrid search over indexed data
- `GET /graph/data` - Retrieve the library graph, optionally scoped to the supplied documents via repeated `doc_id` query parameters
- `GET /graph/entity/{name}` - Retrieve entity details and its relationships
- `GET /graph/path?source=A&target=B` - Find a directed shortest path by name or graph ID. Add `edge_type=DEPENDS_ON` to follow dependencies.
- `GET /debug/retrieval?q=query` - Inspect raw graph + vector retrieval outputs
- `GET /debug/graph?entity=name&hops=2` - View multi-hop graph neighborhood
- `POST /reindex?scope=all` - Rebuild chunks, embeddings, and graph relationships from stored documents. The default `POST /reindex` refreshes embeddings only.
- `GET /stats` - System stats (documents, nodes, edges, chunks)

<br>

</br>

## Tests: -

| Query | Answer(summarized) | Remarks |
|------|--------|---------|
| Why is the Dashboard currently blocked? | Dashboard is blocked due to migration delays causing the user permission endpoint to be unavailable. It depends on Identity Service for permissions. | Works fine |
| What is preventing the Payment Service from going live? | Payment Service cannot go live due to pending compliance certification and an unresolved rate limit upgrade. | Works fine |
| Which components depend on the Identity Service, and why? | The system states Identity Service depends on migration, but no other components are clearly dependent on it. | Needs to be worked on |
| What are the main risks affecting deployment readiness? | The main risks are migration delays, compliance delays, and rate limiting bottlenecks affecting system readiness. | Works fine |
| What dependencies connect Payment Service to Analytics functionality? | Analytics Engine depends on payment event streams from the Payment Service to function correctly. | Works fine |
| What is delaying sandbox testing, and how does it affect the timeline? | Sandbox testing depends on compliance certification and may be delayed by migration and rate limiting issues. | Needs to be worked on |

Current limitations (I'm actively working on them):-

- Entity linking handles explicit matches well but can be improved for implicit relationships.  
- Query entity extraction works reliably, with room for better recall in edge cases.  
- Multi-hop reasoning is functional but not fully consistent across indirect chains.  
- Answer generation is grounded, with minor scope for improving precision in complex queries.

<br>

</br>

## Deployment

### Run on your PC

Install Docker Desktop or Docker Engine with the Compose plugin. From the repository root, run:

```bash
docker compose up --build
```

Open [Selene](http://localhost/) in your browser. You can explore the interface as soon as it starts. The API is available at [localhost:8000/docs](http://localhost:8000/docs). Compose binds both ports to loopback and keeps MongoDB on the Compose network.

For Ask and document ingestion, start Ollama and use an installed chat model. Find its exact name with `ollama list`, then set it in a `.env` file at the repository root. For example, `MODEL_NAME=qwen2.5:1.5b` uses a smaller model if you have installed it with `ollama pull qwen2.5:1.5b`.

Compose calls Ollama at `http://host.docker.internal:11434` by default. Set `BASE_URL` in `.env` if your Ollama endpoint uses a different address. On Linux, you can use the manual setup below when Ollama listens on localhost only. Run `docker compose up -d backend` after updating `.env` to apply the model settings. The first ingest or query may download the MiniLM embedding model.

If a build runs behind a TLS-inspecting proxy, supply a trusted CA bundle as the optional `build_ca` BuildKit secret for both images. The bundle is used during dependency installation.

### Manual setup

Use Python 3.12, Node 24, and a running MongoDB instance. Start the backend from the repository root.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch==2.8.0+cpu'
python -m pip install -r requirements.txt
mkdir -p storage
MLFLOW_TRACKING_URI=sqlite:///storage/mlflow.db python -m uvicorn backend.api.app:app --reload
```

The PyTorch command above targets CPU development on Linux. Use the PyTorch package for your platform if you need a different build. On Windows, activate the virtual environment with `.venv\Scripts\activate` and set `MLFLOW_TRACKING_URI` before starting Uvicorn.

Start Vite in a separate terminal.

```bash
cd frontend
npm ci
npm run dev -- --host 0.0.0.0 --port 5000
```

## Configuration

- `MODEL_NAME` selects the Ollama model and defaults to `qwen2.5:7b-instruct`.
- `BASE_URL` sets the Ollama server and defaults to `http://localhost:11434` for manual setup.
- `GRAPHRAG_MONGO_URI` sets the MongoDB connection and defaults to `mongodb://localhost:27017`.
- `GRAPHRAG_STORAGE_DIR` holds the local graph and vector index and defaults to `storage`.

Run one backend worker per storage directory. Ingestion and reindexing serialize writes within that worker. Retrying an identical normalized document reuses its document and chunk IDs.

### Upgrade an existing library

After updating the backend and frontend, run the following once to rebuild the library with per-chunk extraction and corrected relationship directions. Keep Ollama running for the rebuild.

```bash
curl -f -X POST 'http://localhost:8000/reindex?scope=all'
```

The rebuild stages replacement indexes while the current library serves queries. It needs temporary disk space for both copies. If extraction fails, correct the model connection and retry. Older calendar records may lack attendees and times because earlier versions discarded those fields. Reimport the original calendar files to index that information.

`LLM_CONTEXT` sets Ollama's context window and defaults to 8192. Ask returns the passages and complete paths included in the answer prompt. Citations identify the entries referenced by the answer. A second model pass checks the claims against those entries. The `verification_status` field reports the result. The legacy numeric `confidence` field is 1 for a verified answer and 0 otherwise.

Run the regression suite from the repository root with `python -m unittest discover -s tests`. It uses temporary Chroma storage and stubbed model calls. Set `SELENE_TEST_MONGO_URI` to also exercise full rebuild, rollback, and restart against a disposable Mongo database.

## License
[MIT License](LICENSE) (Placeholder)
