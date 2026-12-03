# Architecture and verification

The prototype has a browser frontend, a Python HTTP service, SQLite storage, and a local Ollama service. Docker Compose starts the app and Ollama and runs a one-time model downloader. The backend handles role checks, routing, retrieval, tool execution, and review decisions.

## Request lifecycle

```mermaid
flowchart TD
    A["Operator request"] --> B["Intent and permissions"]
    B -->|Document question| C["Retrieve evidence"]
    B -->|Workplace tool| D["Check tool policy"]
    C --> E["Laya evidence check"]
    E -->|General question with support| F["Private Qwen draft"]
    E -->|Recognized work-order lookup| G["Check exact recorded field"]
    F --> H["Verify claims and quotes"]
    E -->|Conflict or uncertainty| I["Human review"]
    H -->|Supported citations| J["Operator answer"]
    H -->|Unsupported claim| I
    G -->|Recorded field or blank| J
    G -->|Different recorded values| I
    D -->|Authorized read| K["Read demo data"]
    D -->|Write or protected read| I
    I -->|Approved demo tool| L["Execute and log result"]
```

The diagram shows the main routes. A clear evidence gap can be returned directly. Safety questions go to human review. A rejected tool request records the review decision and leaves the workplace state as it was.

## Ingestion and retrieval

1. The indexer extracts PDF text page by page with `pdftotext` or reads CSV and JSON records.
2. It produces overlapping text passages with their source type, filename, and page or record number. EmbeddingGemma 2 converts each passage into a vector stored in SQLite.
3. At query time, the backend searches ready passages from collections the account can read. It ranks them using cosine similarity, weighted keyword overlap, and exact record IDs. The shortlist prefers distinct documents where possible and can include more than one passage from an explicitly named record.

The bundled demo corpus and the uploaded study corpus are searched separately. The study workspace also has its own request history and review queue.

## Evidence and answer release

- **Laya evidence check.** Laya classifies individual passages and can compare a compact set of excerpts. A procedure's expected value and a work order's observed value can describe different facts. A decisive conflict or plausible disagreement across passages can go to review.
- **Private draft.** Plausible support can let Qwen draft short claims. Each claim cites a retrieved passage and an exact quote. Qwen's thinking call has a bounded output budget. A short structured retry handles incomplete output.
- **Final claim verification.** The backend checks that the quote occurs in the cited passage, then asks Laya whether the quote supports the claim. Each claim must pass the release check before the generated answer is shown. Demo operators can inspect their own trace and verifier outcomes. Unreleased draft text is restricted to reviewers with access and admins.
- **Exact work-order fields.** The demo recognizes the installed-filter and calibrated coolant-flow lookups. It checks for an explicit recorded field associated with the requested asset. It can cite a literal value or a recorded blank. Different values in relevant work orders go to review. The UI distinguishes this exact-field check from Laya's advisory support score.

| Admin setting | Default | What it controls |
| --- | --- | --- |
| Conflict and evidence-gap confidence | 0.80 | Confidence needed for decisive conflict and gap classifications |
| Minimum support for a private draft | 0.50 | Laya's selected support probability before drafting |
| Minimum support to release a claim | 0.80 | Laya's selected support probability after exact-quote validation |

The draft and release checks require the selected label to lead the next option by at least 0.10. These defaults are initial demo settings. Laya's confidence measures how concentrated its choices are. The trace shows the classifier's scores alongside its decisions. [Ollama Laya model card](https://ollama.com/library/laya)

## Reviews and tools

The backend checks tool permissions and reviewer assignment. An operator can send a question through the document pipeline or request an action at `/demo`. The review desk shows the proposed action and arguments, where applicable, before the reviewer responds. An approved write, its simulator update, and its audit event are committed in one SQLite transaction.

| Tool | Result |
| --- | --- |
| Read machine status or search demo tickets | Return records from the local simulator |
| Create ticket | Add a ticket with an ID and update the machine's ticket count |
| Schedule inspection | Mark the simulated inspection as scheduled |
| Record quality hold | Mark the simulated asset as on hold |
| Start or stop simulated machine | Change its simulated state after approval. A quality hold blocks a start. |

A readiness question such as **Restart review** records a reviewer response. A start or stop command explicitly proposes a simulator action. All machinery, tickets, and operational state changes in the demo are fictional.

## Where to read the code

| Area | Source |
| --- | --- |
| API routes, sessions and authorization | [server.py](../prototype/server.py) |
| Intent, verification and review routing | [agent.py](../prototype/agent.py) |
| Ranking and exact fields | [retrieval.py](../prototype/retrieval.py), [record_fields.py](../prototype/record_fields.py) |
| Model API requests | [ollama.py](../prototype/ollama.py) |
| Database and simulator | [store.py](../prototype/store.py), [workplace.py](../prototype/workplace.py) |
| Frontend and technical trace | [app.js](../prototype/web/app.js) |
