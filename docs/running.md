# Running and troubleshooting

## Docker services and data

| Service or volume | Purpose |
| --- | --- |
| `app` | Serves the browser UI and runs the Python backend |
| `ollama` | Hosts local model inference inside the Compose network |
| `models` | Pulls missing models and exits after the download attempts |
| `app-data` | Stores uploads, indexed passages, review history, policy, and simulator state |
| `ollama-data` | Stores downloaded model files |

The app listens on localhost by default. The normal Compose command uses CPU inference. Use the NVIDIA override from the README if Docker can access the GPU. The model downloader normally exits once the weights are ready. Check its logs for pull errors if **Models ready** does not appear.

To stop the app while keeping the demo data and model files, run `docker compose down`. Use the same Compose files you used to start it. To update an existing checkout:

```sh
git pull --ff-only
docker compose up --build
```

## Configuration

Set these variables in an untracked `.env` in the repository root as needed.

| Variable | Default | Purpose |
| --- | --- | --- |
| `EIT_RAG_PORT` | `8080` | Local browser port |
| `OLLAMA_VERSION` | `0.40.15` | Image version used by the Ollama and model downloader services |
| `GENERATOR_MODEL` | `qwen3.5:4b-q4_K_M` | Four-bit generator |
| `VERIFIER_MODEL` | `laya:421m-english-bf16` | Typed decision model |
| `EMBEDDING_MODEL` | `embeddinggemma-2:270m-q8_0-text` | Text embedding model |
| `DEMO_<ACCOUNT>_PASSWORD` | `demo-<account>` | Override a demo account password, for example `DEMO_HSE_PASSWORD` |

If an older `.env` pins a stale Ollama image or model tag, update the override or remove it to pick up the current default. Changing the embedding model requeues previously indexed documents. Changing the verifier uses the existing index.

An 8-bit [ggml-org Laya build](https://huggingface.co/ggml-org/Laya-GGUF) is available as an optional override. Check that it responds to the decision API on your Ollama build before a study:

```sh
env VERIFIER_MODEL=hf.co/ggml-org/Laya-GGUF:Q8_0 docker compose up --build
docker compose exec app python -c 'from prototype.ollama import Ollama; print(Ollama().decide("The filter is installed.", "What is the state of the filter?", {"installed": "It is installed.", "removed": "It has been removed."}))'
```

If the decision call fails with that build, return to the BF16 registry tag.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Startup says models are missing | Run `docker compose logs --tail=80 models` and `docker compose exec ollama ollama list`. Check the resolved tags and the failed pull message. |
| GPU launch fails | Check Docker's GPU support and whether the Compose version recognizes the `gpus` option. The CPU startup command can run without the GPU override. |
| Reviewer cannot open a request | Check the assigned department, the browser session, and whether the requester and reviewer are different accounts. Document reviews also require access to the source collection. |
| Review is approved but the state stays the same | Look for **Proposed action** and **Tool result**. A factual or readiness review records a response. A simulated state change starts with an explicit machine command. |
| A factual answer goes to review | Inspect **Technical** for the retrieval shortlist, Laya's classification, and the release gate. Check whether the expected source was indexed and accessible for the request. |
| Inference feels slow | Inspect **Technical** for model loading, prompt evaluation, and generation timings. Run one question at a time when measuring latency. |

## Original retrieval CLI

The original .NET and Python retrieval prototype is a separate CLI. It uses the .NET 10 SDK and the repository's Python 3.14 environment managed with `uv`:

```sh
dotnet run -- data/storkmind output.json 1000 100 chunks.db
uv run embed_chunks.py chunks.db --model google/embeddinggemma-2
uv run search.py chunks.db "Which filter was installed on MX-240-A?"
```

The two numbers specify chunk size and overlap. The CLI uses its own SQLite database and does not populate the web prototype.
