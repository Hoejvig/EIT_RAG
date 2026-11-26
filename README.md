# EIT RAG · Operations Desk

A local industrial assistant prototype developed for the Experts in Teams course. The simulated MX-240 workplace demonstrates how an operator can check sources, request a human review, and see the result of an approved action.

| Workspace | Purpose |
| --- | --- |
| [Workplace demo](http://localhost:8080/demo) | Bundled MX-240 documents, operator requests, a technical trace, and simulated machines |
| [Demo review desk](http://localhost:8080/demo/review) | Assigned reviewers inspect evidence, approve or reject, and enter a note |
| [Document workspace](http://localhost:8080/) | Upload a separate collection and test questions about your own documents |
| [Document review desk](http://localhost:8080/review) | Review cases from the document workspace |

## Requirements

- Git, Docker Engine or Docker Desktop, and the Docker Compose plugin. The Docker daemon needs to be running and accessible to your account.
- An internet connection for the initial build and model downloads. The default model files total about 4.5 GB. Allow additional disk space for the container images, cache, and uploaded documents.
- A modern web browser. Use two different browsers, two browser profiles, or a normal window and a private window so the two demo accounts have separate sessions.
- A GPU is optional. CPU inference works through the standard Compose configuration and can be slower. The NVIDIA configuration requires a compatible driver and GPU access from Docker. [Docker GPU setup](https://docs.docker.com/compose/how-tos/gpu-support/) · [Ollama Docker setup](https://docs.ollama.com/docker)
- Compose provides Ollama, Python, and the PDF extraction tools. PDF uploads need a selectable text layer. The bundled Laya verifier is intended for English prompts and documents.

## Start the prototype

```sh
git clone --branch feature/storkmind-verification-prototype https://github.com/Hoejvig/EIT_RAG.git
cd EIT_RAG
docker compose up --build
```

If Docker already has NVIDIA GPU support, use this startup command:

```sh
docker compose -f compose.yaml -f compose.gpu.yaml up --build
```

Open [localhost:8080/demo](http://localhost:8080/demo). The first run downloads the models and indexes the bundled PDFs. Wait for **Models ready** before submitting a request. Each teammate runs their own local instance. To choose another port, set `EIT_RAG_PORT` in `.env` and use that port in both browser windows.

| Username | Demo password | What to use it for |
| --- | --- | --- |
| `operator` | `demo-operator` | Submit questions and actions |
| `maintenance` | `demo-maintenance` | Review inspection and ticket actions |
| `hse` | `demo-hse` | Review simulated start and stop actions and restart questions |
| `quality` | `demo-quality` | Review quality holds |
| `specialist` | `demo-specialist` | Review uncertain document answers routed to a specialist |
| `admin` | `demo-admin` | Upload documents, configure policy, and optionally review other accounts' requests |

## Try it with two browser windows

1. In a normal window, sign in as **operator** at [the demo](http://localhost:8080/demo).
2. Choose **Installed filter**, then click **Send**. Expect **FR-22B** and a citation to work order `WO-2026-1048`. Open the citation to read the exact passage. Then try **Missing reading** and check that the answer reports the blank coolant-flow field.
3. Choose **Start simulated machine** in the operator window and click **Send**. Copy the **Open review** link into the second browser or private window. Sign in there as **hse**.
4. Confirm that the review shows **Start simulated machine** for **MX-240-A**. Enter a review note and click **Approve action**. The workplace card changes to **Running** if the simulated asset has no quality hold. Submit **Stop simulated machine** from the operator window and approve its new review to return it to **Stopped**. Check the activity log in the operator window after each approval.
5. Open **Technical** in the operator window to inspect the route, retrieved evidence, verifier outcome, and the tool result. For another walkthrough, try a maintenance ticket or an inspection. [Team testing guide](docs/testing.md)

Review notes record the human decision. The action comes from the proposal displayed on the review page. Use the assigned reviewer account or a different admin account from the one that submitted the request.

## How it works

The app ranks document passages using both embeddings and text matches. Laya checks whether the evidence supports the request, identifies possible conflicts, and evaluates citations for generated answers. Qwen drafts general answers privately before the release check. The two bundled work-order lookups can verify literal fields directly and show Laya's score as advisory. Simulated write actions go through human approval before the backend applies them.

- [Architecture and verification](docs/architecture.md)
- [Test cases and engineer study workflow](docs/testing.md)
- [Configuration, troubleshooting, and original retrieval CLI](docs/running.md)
