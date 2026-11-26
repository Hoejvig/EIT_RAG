# Team testing guide

Follow the [startup instructions](../README.md#start-the-prototype), then wait for **Models ready**. Keep the operator and reviewer open at the same local URL in two separate browsers, browser profiles, or a normal and a private window. Two tabs in the same profile share a session cookie.

## Workplace acceptance tests

Use the **operator** account at `/demo`. Choose a prompt preset, then click **Send**. For each review, copy the **Open review** link to the reviewer window and check the assigned team and proposed action. Sign into the account in the table when switching teams.

| Preset | Reviewer | Expected result |
| --- | --- | --- |
| **Installed filter** | None for the bundled work-order lookup | The answer cites `WO-2026-1048` and gives **FR-22B** as installed. Expanding the citation shows the quote. |
| **Missing reading** | None for the bundled work-order lookup | The cited coolant-flow field is blank. The app gives no numerical reading. |
| **Machine status** | None with default policy | The answer shows the current simulated state and records for MX-240-A. |
| **Start simulated machine** | HSE | With no quality hold, approval changes the state to **Running** and adds an activity entry. |
| **Stop simulated machine** | HSE | Approval changes the state to **Stopped**. Rejection leaves it running if it was running before. |
| **Schedule inspection** | Maintenance | Approval changes the inspection field to **Scheduled** and adds an activity entry. |
| **Demo ticket** | Maintenance | Approval shows a new ticket ID, increments the machine's ticket count, and adds **Ticket opened** to the activity log. |
| **Quality hold** | Quality | Approval records a hold on MX-240-B. A subsequent start request for that asset cannot change it to **Running** while the hold is active. |

For an approval test, record the machine state or ticket count before submitting the request. Check it once while the request is awaiting review and again after the reviewer clicks **Approve action**. The review page should report the result, while the operator can see the note and workplace update. Use a fresh request to test the opposite decision. Demo state persists between restarts.

Use the **Technical** tab to inspect retrieval rank, Laya's evidence decision, the verification method, and the tool result. A demo action can skip drafting. A direct work-order lookup can skip Qwen drafting and still show a completed **Verify** stage. General questions may be routed to review when the verifier lacks enough evidence.

## Run a study with an engineer

1. Sign in as **admin** at [the document workspace](http://localhost:8080/). Upload a few documents into a new collection and wait for them to appear as ready in the catalog.
2. Assign each document a source type. PDF inputs need extractable text. CSV needs a header, JSON accepts an object or an array of objects, and each upload can be up to 10 MiB.
3. In **Permissions and review rules**, grant the operator and any participating reviewer access to that collection. New collections start with admin access.
4. Sign in as **operator** at `/` in the other browser. Ask a known-answer question, one where the fact is absent, and one where two documents disagree about the same fact. For a clear conflict test, use two records about the same event, with different values for the same field.
5. If a case goes to review, open its link in the assigned reviewer's window. The study review desk lives at `/review`. The reviewer can inspect the excerpts and respond with a note.
6. Compare the answer with the expected source page or record. Record whether retrieval found it, whether the answer cited it accurately, and whether the app withheld unsupported claims or routed uncertainty to review.

| Suggested observation | Record |
| --- | --- |
| Ground truth | Expected answer, known gap, or competing claims |
| Retrieval | Whether the necessary passage appears in the shortlist |
| Verification | Whether the trace explains release, withholding, or escalation |
| Human review | Assigned team and whether the reviewer could make a decision from the evidence |
| Latency | Time from submission to answer or review, plus any unusually slow stage |

These study cases also provide a small labeled set for evaluating the draft, release, and conflict thresholds. Record the settings with each run when comparing thresholds.

## Automated checks

Run from the repository root with Python 3.13 or later and Poppler's `pdftotext` installed on the host:

```sh
python3 -m unittest discover -s tests -v
docker compose config --quiet
docker compose -f compose.yaml -f compose.gpu.yaml config --quiet
```

The automated tests use scripted model responses. Use the live walkthrough to check model downloads, answer quality, actual timing, and browser updates.
