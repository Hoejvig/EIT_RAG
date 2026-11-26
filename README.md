# EIT_RAG
Proof of concept RAG system for checking StorkMind Storkagent. Developed for Experts in Transformative Teams course.

## Operations Desk prototype

Start the app and its local Ollama service from this checkout:

```sh
docker compose up --build
```

Open the [document workspace](http://127.0.0.1:8080/) for a study using uploaded
documents. Open the [workplace demo](http://127.0.0.1:8080/demo) for the fictional
MX-240 work cells. The two workspaces have separate search corpora, request
histories, and review queues. First start pulls Qwen3.5 4B with 4-bit weights
(`qwen3.5:4b-q4_K_M`), Laya, and EmbeddingGemma 2 270M, then indexes the bundled
MX-240 PDFs for the demo. Model downloads, uploads,
runs, reviews, and simulated workplace changes persist in Docker volumes.

If the app is still waiting for models, inspect the pull service and the Ollama
server's model list:

```sh
docker compose logs --tail=80 models
docker compose exec ollama ollama list
```

The default Docker setup uses Ollama 0.40.15 and explicit Linux-compatible
`laya:421m-english-bf16` and `embeddinggemma-2:270m-q8_0-text` tags. If upgrading
an existing checkout, remove any stale overrides for `OLLAMA_VERSION`,
`VERIFIER_MODEL`, and `EMBEDDING_MODEL` from your environment or `.env`, then run
`docker compose up --build` again. Existing volumes are reused, and previously
indexed documents are re-embedded when the embedding tag changes.

For an NVIDIA host with Docker GPU support:

```sh
docker compose -f compose.yaml -f compose.gpu.yaml up --build
```

### Try the 8-bit Laya verifier

The starter uses Ollama's registry build of Laya (BF16). The ggml-org
[Laya GGUF repository](https://huggingface.co/ggml-org/Laya-GGUF) publishes a
449 MB Q8_0 build. To try it with the same decision API, set
`VERIFIER_MODEL=hf.co/ggml-org/Laya-GGUF:Q8_0` in `.env` or run:

```sh
env VERIFIER_MODEL=hf.co/ggml-org/Laya-GGUF:Q8_0 docker compose up --build
```

Add the same GPU Compose files as above if you use the NVIDIA setup. After the
download, check a decision inside the app container:

```sh
docker compose exec app python -c 'from prototype.ollama import Ollama; print(Ollama().decide("The filter is installed.", "What is the state of the filter?", {"installed": "The filter is installed.", "removed": "The filter has been removed."}))'
```

A successful response contains a label and confidence. If your Ollama build
rejects the decision request, use `VERIFIER_MODEL=laya:421m-english-bf16`.
Changing the verifier does not require re-indexing documents.

| Account | Demo password | Access |
| --- | --- | --- |
| `operator` | `demo-operator` | Operator view and own requests |
| `maintenance` | `demo-maintenance` | Maintenance reviews and trace |
| `quality` | `demo-quality` | Quality reviews and trace |
| `hse` | `demo-hse` | HSE reviews and trace |
| `specialist` | `demo-specialist` | Specialist reviews and trace |
| `admin` | `demo-admin` | All traces, reviews, documents, and policy |

The app binds to localhost. The accounts are fixed demo roles. Change their
passwords with the corresponding `DEMO_<ACCOUNT>_PASSWORD` Compose variables.
Use separate browser profiles to keep an operator and a reviewer signed in at
the same time. Set `EIT_RAG_PORT` if port 8080 is already in use.

### Study with an engineer

1. At `/`, sign in as **Admin**, upload the study documents, and wait for the
   catalog to show that they are indexed. PDF inputs need an extractable text
   layer. CSV needs a header. JSON accepts an object or an array of objects.
   Files can be up to 10 MiB.
2. Grant the operator and any participating reviewer access to the collection
   under **Permissions and review rules**. New collections start with admin access.
3. Sign in as **Operator** at `/` and ask questions about those documents.
   The view shows processing progress and citations. Review requests link to
   `/review`. Assigned reviewers can open those cases and respond there.
   Use separate browser profiles to watch both sides simultaneously.

### Demo walkthrough

1. At `/demo`, sign in as **Operator** and try **Installed filter** or
   **Missing reading**. In **Technical**, follow the clickable pipeline and
   inspect source scores, the classifier's outcomes, and the backend rule used
   to decide what happened.
2. Try **Machine status** for a read from the simulated workplace. Try
   **Schedule inspection**, **Quality hold**, or **Demo ticket** for an action
   requiring human approval.
3. Open the review link or go to `/demo/review`. Sign in there as the assigned
   **Maintenance** or **Quality** reviewer, or as **Admin**. Inspect the
   evidence and proposed action, then approve or reject with a note.
4. Watch the workplace's machine record and activity log update after approval.
   An approved ticket shows its ID and increments the machine's ticket count.
   **Start simulated machine** changes its state to **Running** after HSE approval,
   provided the simulated machine has no open quality hold. **Stop simulated machine**
   sets the state to **Stopped** after HSE approval. **Restart review**
   records an HSE response for a readiness question.

An explicit inspection command such as “Schedule a maintenance inspection for
MX-240-A to check the coolant flow field.” goes directly through argument and
permission checks to Maintenance review. The reviewer sees the proposed asset
and the operator's reason. **Installed filter** exercises the draft and
citation-verification stages when Laya finds sufficient evidence.

### Verification and storage

- Qwen uses thinking mode for cited answers and a short structured response for
  intent routing. The trace logs the proposals, backend decisions, and reported
  model loading and generation times.
- Retrieval ranks accessible chunks by embedding similarity and weighted term
  overlap. It boosts explicitly named record IDs and prefers a shortlist of
  distinct documents. The existing Ollama EmbeddingGemma 2 index needs no rebuild
  for this change. The CLI index below remains a separate database.
- Laya uses Ollama's English typed decision API. Short passages are checked
  individually, with a combined excerpt check and exact-quote verification for
  generated claims. Plausible evidence can trigger a private draft. The answer
  is released only after each exact quote and its support check pass. The trace
  shows Laya's label probabilities and classifier confidence.
- The admin defaults use 0.50 support probability for drafting, 0.80 for release,
  and 0.80 classifier confidence for decisive conflicts or evidence gaps.
  Draft and release decisions also require the selected label to lead the
  next choice by 0.10. These are initial demo settings. Measure them against
  labeled examples from the study before treating them as calibrated.
- The demo's installed-filter and calibrated-coolant questions also check
  explicit fields in indexed work orders associated with the requested asset.
  A literal field can be cited directly, including a recorded blank.
  Different values across relevant records go to review. For these direct
  lookups, the trace distinguishes the exact-field check from Laya's advisory
  score. Other document answers use the draft and Laya release gate.
- Tool permissions are enforced server-side. The demo reads machine status and
  searches tickets, and can propose a ticket, inspection, or quality hold.
  Approval, its workplace change, and the audit event share a SQLite transaction.
  Trace access follows account and source permissions. Demo operators can inspect
  their own run traces.

### Development checks

The app uses Python 3.13+ and Poppler's `pdftotext`. To check the application
rules and Ollama request formats without downloading models:

```sh
python3 -m unittest discover -s tests -v
docker compose config --quiet
```

For a live run, use Compose and the walkthrough above. Existing Ollama installations
can also run the app directly after pulling the three models. Run
`python3 -m prototype.server` from this directory and set `OLLAMA_URL` if needed.

## Original retrieval CLI

Process PDFs from the repository directory:

```sh
dotnet run -- data/storkmind output.json
```

Arguments are the input PDF file or folder, output JSON path, optional numeric chunk size
(default `1000`), optional numeric overlap (default `100`), and optional SQLite database path:

```sh
dotnet run -- data/storkmind output.json 1000 100 chunks.db
```

Do not include `processPdf.cs` after `--`; all arguments after `--` are passed to the program.
Quote paths containing spaces.

Re-running with the same PDFs and chunk settings reports chunks as **unchanged
(already indexed)**. These chunks are already in SQLite; no data is missing, and
existing embeddings are preserved. Changed chunks are updated automatically.

PDF indexing does not generate embeddings. To generate missing embeddings after
indexing, run the separate embedding step with the same database path:

```sh
uv run embed_chunks.py rag.db --model google/embeddinggemma-2
```


To run a query against the indexed PDFs, use the `query.py` script with the same database path and a query string:

```sh
uv run search.py rag.db "<your query here>"
```
