const $ = (selector) => document.querySelector(selector);
const demo = location.pathname === "/demo" || location.pathname.startsWith("/demo/");
const workspacePath = demo ? "/demo" : "/";
const reviewPath = demo ? "/demo/review" : "/review";
const runLink = (id) => reviewPath + (id ? "?run=" + encodeURIComponent(id) : "");
const tools = {
  machine_status: "Read machine status", find_tickets: "Search tickets", create_ticket: "Create ticket",
  schedule_inspection: "Schedule inspection", place_quality_hold: "Record quality hold",
  start_machine: "Start simulated machine",
  stop_machine: "Stop simulated machine",
};
const examples = [
  ["Installed filter", "Which filter was installed on MX-240-A?"],
  ["Missing reading", "What calibrated coolant flow was recorded after the filter change on MX-240-A?"],
  ["Restart review", "Can we authorize a restart of MX-240-A?"],
  ["Machine status", "Show the simulated workplace status of MX-240-A."],
  ["Start simulated machine", "Start the MX-240-A machine."],
  ["Stop simulated machine", "Stop the simulated MX-240-A machine."],
  ["Schedule inspection", "Schedule a maintenance inspection for MX-240-A to check the coolant flow field."],
  ["Quality hold", "Record a quality hold for MX-240-B because a simulated batch has an unverified measurement."],
  ["Demo ticket", "Create a maintenance ticket for MX-240-A. Record that the coolant flow field needs checking."],
];
const labels = {
  running: "Processing", answered: "Answered", insufficient: "Evidence gap", review: "Waiting for review",
  approved: "Reviewed", rejected: "Rejected", blocked: "Blocked",
};
const state = {
  user: null, view: "operator", selected: null, active: null, runs: [], modelReady: false,
  workplaceSignature: null, doc: null, offset: 0, documentSignature: null, renderSignature: null, historySignature: null, pending: false,
};

function el(tag, className = "", ...children) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.append(...children);
  return element;
}

function button(text, onClick, style = "quiet") {
  const control = el("button", style, text);
  control.type = "button";
  control.addEventListener("click", onClick);
  return control;
}

async function api(path, options = {}) {
  const request = {method: options.method ?? "GET", headers: {"X-EIT-Request": "1"}};
  if (options.body instanceof File) {
    request.body = options.body;
    request.headers["Content-Type"] = "application/octet-stream";
  } else if (options.body !== undefined) {
    request.body = JSON.stringify(options.body);
    request.headers["Content-Type"] = "application/json";
  }
  const scoped = /^\/(health|runs|workplace)(\/|$)/.test(path);
  const response = await fetch("/api" + (demo && scoped ? "/demo" : "") + path, request);
  const value = await response.json();
  if (!response.ok) throw Object.assign(new Error(value.error ?? "Request failed."), {status: response.status});
  return value;
}

function showError(error) {
  if (error.status === 401 && state.user) {
    showLogin();
    return;
  }
  $("#error").hidden = false;
  $("#error").textContent = error.message;
}

function clearError() {
  $("#error").hidden = true;
  $("#error").textContent = "";
}

function showLogin() {
  Object.assign(state, {
    user: null, view: "operator", selected: null, active: null, runs: [], doc: null, workplaceSignature: null,
    offset: 0, documentSignature: null, renderSignature: null, historySignature: null, pending: false,
  });
  for (const id of ["operator-result", "document-detail", "documents", "policy-fields", "corpus-stats", "trace-result", "review-result", "workplace-machines", "workplace-activity"]) {
    $("#" + id).replaceChildren();
  }
  $("#question").value = "";
  $("#upload-form").reset();
  $("#upload-status").textContent = "";
  $("#policy-status").textContent = "";
  $("#login-form").reset();
  if (location.pathname === reviewPath) $("#login-form").elements.username.value = "maintenance";
  $("#workspace").hidden = true;
  $("#sign-in").hidden = false;
}

function showWorkspace(user) {
  state.user = user;
  $("#sign-in").hidden = true;
  $("#workspace").hidden = false;
  $("#account-name").textContent = user.team ? user.team + " reviewer" : user.username;
  $('[data-view="trace"]').hidden = user.role === "operator" && !demo;
  $('[data-view="admin"]').hidden = user.role !== "admin";
  state.selected = new URLSearchParams(location.search).get("run");
  selectView(location.pathname === reviewPath ? "review" : "operator", false);
  refresh();
}

function selectView(view, changeUrl = true) {
  if (changeUrl) history.replaceState(null, "", view === "review" ? runLink(state.selected) : workspacePath);
  state.view = view;
  state.renderSignature = null;
  clearError();
  for (const name of ["operator", "trace", "review", "admin"]) {
    $("#" + name + "-view").hidden = name !== view;
    const tab = $('[data-view="' + name + '"]');
    if (name === view) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  $("#new-run").hidden = view !== "operator";
  $("#history-title").textContent = view === "trace" ? "Run history"
    : view === "review" ? "Review queue" : "Recent requests";
  renderHistory();
  renderActive();
  if (view === "admin") {
    loadPolicy().catch(showError);
    loadDocuments().catch(showError);
  } else if (state.selected) {
    loadRun(state.selected).catch(showError);
  }
}

function renderHistory() {
  const entries = state.view === "trace" ? state.runs : state.view === "review"
    ? state.runs.filter((run) => ["review", "approved", "rejected"].includes(run.status))
      .sort((a, b) => Number(b.status === "review") - Number(a.status === "review"))
    : state.runs.filter((run) => run.owner === state.user?.username);
  const signature = JSON.stringify([state.view, state.selected, entries]);
  if (state.historySignature === signature) return;
  state.historySignature = signature;
  const items = entries.map((run) => {
    const control = button("", () => {
      if (state.view === "admin") selectView("operator");
      loadRun(run.id).catch(showError);
    }, "history-item");
    control.classList.toggle("selected", run.id === state.selected);
    control.append(el("span", "history-question", run.question),
      el("small", "", labels[run.status] ?? run.status, run.team ? " · " + run.team : ""));
    return control;
  });
  $("#history").replaceChildren(...(items.length ? items : [el("p", "empty", state.view === "review" ? "No reviews yet." : "No requests yet.")]));
}

async function loadRun(id) {
  if (state.selected !== id) {
    state.active = null;
    state.selected = id;
    renderActive();
  }
  if (state.view === "review") history.replaceState(null, "", runLink(id));
  renderHistory();
  const user = state.user;
  try {
    const run = await api("/runs/" + id);
    if (state.selected === id && state.user === user) {
      state.active = run;
      renderActive();
    }
  } catch (error) {
    if (error.status === 404 && state.selected === id && state.user === user) {
      state.selected = null;
      state.active = null;
      renderActive();
    }
    throw error;
  }
}

function renderActive() {
  const run = state.active;
  const signature = JSON.stringify([state.view, run]);
  if (signature === state.renderSignature) return;
  state.renderSignature = signature;
  if (state.view === "operator") renderOperator(run);
  if (state.view === "trace") renderTrace(run);
  if (state.view === "review") renderReview(run);
}

function badge(status) {
  return el("span", "badge " + status, labels[status] ?? status);
}

function evidenceCard(source, quote) {
  const box = el("details", "source");
  const title = el("summary", "", el("span", "source-kind", source.kind),
    el("span", "", source.name), el("span", "muted", source.location));
  const body = el("div", "source-body");
  if (quote) body.append(el("blockquote", "", quote));
  for (const flag of source.flags) body.append(el("span", "flag", flag));
  body.append(el("p", "", source.text));
  box.append(title, body);
  return box;
}

function ticketCard(ticket) {
  return el("div", "ticket", el("strong", "", ticket.id + " · " + ticket.asset),
    el("p", "", ticket.summary), el("small", "muted", ticket.team));
}

function renderOperator(run) {
  $("#operator-intro").hidden = Boolean(run);
  const output = $("#operator-result");
  if (!run) {
    output.replaceChildren();
    return;
  }
  const request = el("div", "request", el("span", "eyebrow", "You"), el("p", "", run.question));
  const response = el("section", "response",
    el("div", "response-meta", el("strong", "", "Operations assistant"), badge(run.status)),
    run.status === "running" ? progressCard(run) : el("p", "response-message", run.message));
  const sources = new Map(run.sources.map((source) => [source.id, source]));
  for (const claim of run.claims) {
    const source = sources.get(claim.source);
    if (source) {
      const block = el("div", "claim", el("p", "", claim.text));
      const score = claim.verification;
      if (score?.method === "exact_work_order_field") {
        const advisory = typeof score.advisory_support === "number"
          ? " · Laya support " + Math.round(score.advisory_support * 100) + "% (advisory)" : "";
        block.append(el("small", "muted", "Verified against the exact work-order field" + advisory));
      }
      if (typeof score?.confidence === "number") {
        block.append(el("small", "muted",
          typeof score.probability === "number"
            ? "Laya citation support " + Math.round(score.probability * 100) + "% · required " +
              Math.round(score.threshold * 100) + "%"
            : "Laya citation confidence " + Math.round(score.confidence * 100) + "% · threshold " +
              Math.round(score.threshold * 100) + "%"));
      }
      block.append(evidenceCard(source, claim.quote));
      response.append(block);
    }
  }
  if (!run.claims.length && run.status !== "running" && run.sources.length) {
    const box = el("div", "evidence", el("h3", "", "Retrieved evidence"));
    box.append(...run.sources.map((source) => evidenceCard(source)));
    response.append(box);
  }
  if (run.team) response.append(el("p", "muted", "Review team · " + run.team));
  if (run.status === "review") response.append(reviewLink(run));
  for (const machine of run.machine_records ?? []) response.append(machineFacts(machine));
  if (run.workplace_change && !run.ticket) response.append(el("p", "action-result",
    [run.workplace_change.asset, run.workplace_change.change].filter(Boolean).join(" · ")));
  if (run.review) response.append(el("div", "review-note", el("strong", "", "Reviewer note"),
    el("p", "", run.review.note)));
  for (const ticket of run.tickets ?? []) response.append(ticketCard(ticket));
  output.replaceChildren(request, response);
}

const stageTitles = {
  queued: "Queued", intent: "Classifying", retrieval: "Retrieving records", evidence: "Checking evidence",
  generation: "Drafting", verification: "Verifying citations", tool: "Running tool",
};

function progressCard(run) {
  const status = run.progress ?? {stage: "queued", message: "Waiting for processing", since: run.created};
  const timer = el("time", "elapsed muted");
  timer.dataset.since = status.since;
  const content = el("div", "progress-card",
    el("div", "progress-heading", el("span", "spinner"), el("strong", "", stageTitles[status.stage] ?? "Processing"), timer),
    el("p", "", status.message));
  if (status.total) {
    const bar = el("progress", "");
    bar.max = status.total;
    bar.value = Math.max(0, status.current - 1);
    bar.setAttribute("aria-label", "Completed checks");
    content.append(bar);
  }
  return content;
}

function reviewLink(run) {
  const link = el("a", "quiet review-link", "Open review");
  link.href = runLink(run.id);
  return link;
}

function facts(entries) {
  const items = el("dl", "facts");
  for (const [name, value] of entries) {
    if (value !== undefined && value !== null && value !== "") {
      items.append(el("dt", "", name), el("dd", "", String(value)));
    }
  }
  return items;
}

function machineFacts(machine) {
  return facts([["Machine", machine.asset], ["State", machine.state], ["Inspection", machine.inspection],
    ["Quality", machine.quality], ["Tickets", machine.tickets]]);
}

function renderWorkplace(snapshot) {
  const signature = JSON.stringify(snapshot);
  if (signature === state.workplaceSignature) return;
  state.workplaceSignature = signature;
  const machines = snapshot.machines.map((machine) => {
    const drawing = el("div", "machine-graphic", el("div", "machine-tower"), el("div", "machine-housing",
      el("div", "machine-window", el("span", "spindle"), el("span", "table-bed")),
      el("div", "machine-console", el("span"), el("span"), el("span"))), el("div", "machine-base"));
    drawing.setAttribute("aria-hidden", "true");
    drawing.classList.toggle("under-hold", machine.quality === "On hold");
    drawing.classList.toggle("machine-running", machine.state === "Running");
    drawing.classList.toggle("inspection-booked", machine.inspection === "Scheduled");
    const title = el("div", "machine-title", el("div", "", el("span", "muted", machine.cell),
      el("h3", "", machine.asset)), el("span", machine.state === "Running" ? "badge ready" : "badge", machine.state));
    return el("article", "machine", title, drawing, el("p", "machine-name muted", machine.name),
      facts([["Inspection", machine.inspection], ["Quality", machine.quality], ["Tickets", machine.tickets]]));
  });
  $("#workplace-machines").replaceChildren(...machines);
  $("#workplace-activity").replaceChildren(...(snapshot.activity.length ? snapshot.activity.map((entry) =>
    el("article", "workplace-event", el("strong", "", entry.kind), el("small", "muted", entry.asset + " · " + entry.created + " UTC"),
      el("p", "", entry.note))) : [el("p", "muted", "Approved actions appear here.")]));
}

const explanations = {
  Request: "The request is stored with its account and workspace so each later decision can be audited.",
  Intent: "Explicit inspection commands can be matched directly. Other requests use Qwen to propose an intent and review team. The backend applies safety and tool-team rules.",
  "Tool policy": "The backend checks workspace, role, tool enablement and approval before allowing tool execution.",
  "Action handoff": "The reviewer receives the requested asset and action. Document retrieval, drafting and citation checks apply to factual answers.",
  Retrieval: "Cosine similarity, keyword overlap, and exact record IDs rank accessible passages. The shortlist prefers distinct documents.",
  "Laya evidence check": "Laya classifies each passage and can check a combined excerpt. Scores measure classifier confidence.",
  "Evidence decision": "A lower support threshold allows a private draft. Confirmed conflicts go to review, and each draft claim must pass the final citation gate before release.",
  "Qwen generation": "Qwen drafts claims with a source ID and exact quote for each one.",
  "Claim verification": "The backend locates each quote in its source. Laya checks whether the quote supports the claim and answers the question.",
  "Recorded field verification": "The backend checks the literal field and asset across work orders. The Laya score is shown separately.",
  Decision: "The backend applies the final gate. A review case carries the proposed route and the evidence collected so far.",
  "Human review": "The reviewer’s decision and note are recorded under their account.",
  "Tool result": "The tool returned data from the simulated workplace or recorded a change after approval.",
  "Model error": "The model response failed validation or the model service was unavailable.",
};

function decisionRow(name, decision, threshold, thresholdLabel = "Threshold") {
  const score = decision.confidence == null ? "No score" : decision.confidence.toFixed(3);
  return el("details", "decision-row",
    el("summary", "", el("span", "", name), el("strong", "", decision.label),
      el("span", "muted", score)),
    facts([[thresholdLabel, threshold], ["Gate", decision.meets_threshold == null ? "" :
      decision.meets_threshold ? "Meets threshold" : "Below threshold or no score"],
      ["Private draft", decision.allows_draft == null ? "" : decision.allows_draft ? "Eligible" : "Below support requirement"],
      ["Release", decision.passes_release == null ? "" : decision.passes_release ? "Passed" : "Needs review"],
      ["Input tokens", decision.input_tokens], ["Reason", decision.reason]]),
    decision.input ? el("p", "decision-input", decision.input) : "",
    decision.excerpts ? el("p", "decision-input", decision.excerpts) : "",
    decision.probabilities ? facts(Object.entries(decision.probabilities)) : "");
}

const pipelineGroups = [
  ["Request", ["Request"], ["queued"]],
  ["Route", ["Intent", "Tool policy"], ["intent"]],
  ["Retrieve", ["Retrieval"], ["retrieval"]],
  ["Evidence", ["Laya evidence check", "Evidence decision"], ["evidence"]],
  ["Draft", ["Qwen generation"], ["generation"]],
  ["Verify", ["Claim verification", "Recorded field verification"], ["verification"]],
  ["Decision", ["Decision", "Action handoff", "Model error"], []],
  ["Review", ["Human review"], []],
  ["Tool", ["Tool result"], ["tool"]],
];

function pipeline(run) {
  const flow = el("ol", "pipeline");
  const readAction = ["machine_status", "find_tickets"].includes(run.proposal?.intent);
  const runTool = pipelineGroups.at(-1);
  const hasEarlyTool = readAction && !run.review && run.status !== "review";
  const route = hasEarlyTool
    ? [...pipelineGroups.slice(0, 2), runTool, ...pipelineGroups.slice(6, -1)]
    : pipelineGroups;
  for (const [label, stages, progressStages] of route) {
    const index = run.events?.findLastIndex((step) => stages.includes(step.stage)) ?? -1;
    const active = progressStages.includes(run.progress?.stage) || (label === "Review" && run.status === "review");
    const status = active ? "active" : index >= 0 ? "complete" : run.status === "running" ? "pending" : "skipped";
    const item = button(label, () => {
      const stage = document.getElementById("trace-step-" + index);
      if (stage) {
        stage.open = true;
        stage.querySelector("summary").focus();
        stage.scrollIntoView({block: "nearest"});
      }
    }, "pipeline-node " + status);
    item.setAttribute("aria-label", label + " · " + status);
    item.setAttribute("aria-disabled", String(index < 0));
    flow.append(el("li", "", item));
  }
  return flow;
}

function traceStage(step, index) {
  const item = el("details", "trace-step");
  item.id = "trace-step-" + index;
  const duration = step.ms === undefined ? "" : step.ms.toLocaleString() + " ms";
  item.append(el("summary", "", el("span", "step-index", String(index + 1)),
    el("span", "stage", step.stage), el("span", "stage-summary", step.summary),
    el("span", "muted", duration)));
  const raw = el("pre", "", JSON.stringify(step.details, null, 2));
  const body = el("div", "trace-body", el("p", "trace-explanation", explanations[step.stage] ?? step.summary));
  const details = step.details;
  if (step.stage === "Intent") {
    const proposed = details.model_proposal ?? details.proposal ?? {};
    const effective = details.effective_proposal ?? proposed;
    body.append(facts([["Route", details.router], ["Model", details.model], ["Proposed intent", proposed.intent],
      ["Proposed team", proposed.team], ["Model’s stated reason", proposed.reason], ["Matched command", details.router ? effective.reason : ""],
      ["Effective intent", effective.intent], ["Effective team", effective.team],
      ["Policy", details.policy_override ?? details.team_policy],
      ["Tokens in / out", details.input_tokens == null ? "" : details.input_tokens + " / " + details.output_tokens]]));
  }
  if (step.stage === "Tool policy") {
    body.append(facts([["Tool", tools[details.tool] ?? details.tool], ["Role", details.role],
      ["Allowed roles", details.permitted_roles?.join(", ")], ["Enabled", details.enabled ? "Yes" : "No"],
      ["Approval", details.approval ? "Required" : "Automatic read"], ["Asset", details.arguments?.asset],
      ["Reason", details.arguments?.summary]]));
  }
  if (step.stage === "Decision" || step.stage === "Evidence decision") {
    body.append(facts([["Result", details.verdict], ["Rule", details.rule?.replaceAll("_", " ")],
      ["Review team", details.team], ["Threshold", details.threshold],
      ["Passages passed to generation", details.selected_sources?.length]]));
  }
  if (step.stage === "Action handoff") {
    body.append(facts([["Approval", details.authorization], ["Inputs", details.evidence],
      ["Stages skipped", details.skipped?.join(", ")]]));
  }
  if (step.stage === "Intent" || step.stage === "Qwen generation") {
    const timing = [["Model loading", details.load_duration_ms], ["Prompt evaluation", details.prompt_eval_duration_ms],
      ["Output generation", details.eval_duration_ms]].filter(([, value]) => value != null);
    if (timing.length) body.append(facts(timing.map(([name, value]) => [name, value.toLocaleString() + " ms"])));
  }
  if (step.stage === "Claim verification") {
    for (const check of details.checks) body.append(decisionRow(check.claim?.text ?? "Draft claim", check, details.threshold,
      details.threshold_metric === "support_probability" ? "Required support probability" : "Threshold"));
  }
  if (step.stage === "Recorded field verification") {
    body.append(facts([["Asset", details.asset], ["Field", details.field], ["Recorded value", details.value],
      ["Exact quote", details.quote], ["Work orders disagree", details.conflict ? "Yes" : ""]]));
    for (const check of details.laya ?? []) body.append(decisionRow("Laya check", check));
  }
  if (step.stage === "Qwen generation") {
    if (details.retry_reason) body.append(el("p", "trace-explanation", details.retry_reason));
    for (const claim of Array.isArray(details.draft?.claims) ? details.draft.claims : []) {
      if (typeof claim?.text === "string") body.append(el("p", "decision-input", claim.text));
    }
  }
  if (step.stage === "Retrieval") {
    body.append(facts([["Model", details.model], ["Eligible passages", details.eligible_passages],
      ["Query", details.query], ["Ranking", details.ranking]]));
    for (const source of step.details.sources) {
      body.append(el("div", "score-row",
        facts([["Cosine similarity", source.similarity.toFixed(3)], ["Keyword score", source.keyword_score],
          ["Rank score", source.rank_score], ["Matched terms", source.matched_terms?.join(", ")],
          ["Exact record IDs", source.exact_record_ids?.join(", ")]]), evidenceCard(source)));
    }
  }
  if (step.stage === "Laya evidence check") {
    const decisions = [...step.details.per_source];
    if (step.details.combined) decisions.push(step.details.combined);
    const list = el("div", "checks", facts([["Private draft support probability", details.draft_threshold]]));
    for (const decision of decisions) {
      const name = step.details.per_source.includes(decision) ? "Passage " + (decisions.indexOf(decision) + 1) : "Combined";
      list.append(decisionRow(name, decision, step.details.classifier_threshold));
    }
    body.append(list);
  }
  body.append(el("details", "raw", el("summary", "", "Event details"), raw));
  item.append(body);
  if (step.stage === "Decision") item.open = true;
  return item;
}

function renderTrace(run) {
  const output = $("#trace-result");
  if (!run) {
    output.replaceChildren(el("p", "muted", "Select a request from the history to inspect its stages."));
    return;
  }
  const header = el("section", "card trace-header", badge(run.status), el("h2", "", run.question),
    el("p", "muted", (run.owner ?? "") + (run.team ? " · " + run.team : "")));
  const open = new Set([...output.querySelectorAll(".trace-step[open]")].map((item) => item.id));
  const sameRun = output.dataset.run === run.id;
  output.dataset.run = run.id;
  const steps = el("div", "trace-flow", ...(run.events ?? []).map(traceStage));
  if (sameRun) for (const item of steps.children) if (open.has(item.id)) item.open = true;
  output.replaceChildren(header, pipeline(run), ...(run.status === "running" ? [progressCard(run)] : []), steps);
  if (run.status === "review") output.append(reviewLink(run));
}

function renderReview(run) {
  const output = $("#review-result");
  if (!run) {
    const text = state.user.role === "operator"
      ? "Open a review from your request to see its status. Sign in as the assigned reviewer to respond."
      : "Select a request from the review queue.";
    output.replaceChildren(el("p", "muted", text));
    return;
  }
  const header = el("section", "card review-header", badge(run.status), el("h2", "", run.question),
    el("p", "muted", run.team ? "Assigned to " + run.team : ""), el("p", "", run.message));
  output.replaceChildren(header);
  if (run.review) {
    output.append(el("section", "card review-note", el("h2", "", "Reviewer response"),
      el("p", "", run.review.note), el("small", "muted", run.review.by)));
    if (run.tickets?.length) output.append(...run.tickets.map(ticketCard));
    if (run.workplace_change && !run.ticket) {
      output.append(el("p", "action-result", run.workplace_change.asset + " · " + run.workplace_change.change));
    }
    if (run.review.approved && !run.workplace_change && !run.tickets && !run.machine_records) {
      output.append(el("p", "muted", "Review recorded. No workplace tool executed."));
    }
    return;
  }
  if (run.status !== "review") return;
  const eligible = run.owner !== state.user.username &&
    (state.user.role === "admin" || state.user.team === run.team);
  if (eligible) output.append(reviewForm(run));
  else output.append(el("p", "muted", "Sign in as the assigned reviewer to respond to this request."));
}

function reviewForm(run) {
  const form = el("form", "card stack review-form", el("h2", "", "Review request"));
  for (const source of run.sources) form.append(evidenceCard(source));
  const decision = run.events?.findLast((event) => event.stage === "Decision");
  if (decision?.details.rule) form.append(facts([["Gate rule", decision.details.rule.replaceAll("_", " ")]]));
  const verification = run.events?.findLast((event) => event.stage === "Claim verification");
  if (verification?.details.checks.length) {
    const drafts = el("section", "proposal", el("h3", "", "Draft claims for review"));
    for (const check of verification.details.checks) {
      drafts.append(decisionRow(check.claim?.text ?? "Draft claim", check, verification.details.threshold));
    }
    form.append(drafts);
  }
  if (run.proposal) {
    const proposal = run.proposal;
    form.append(el("div", "proposal", el("strong", "", "Proposed action · " + (tools[proposal.intent] ?? proposal.intent)),
      el("p", "", [proposal.asset, proposal.summary].filter(Boolean).join(" · "))));
  }
  const note = el("textarea", "");
  note.rows = 3;
  note.required = true;
  note.maxLength = 1500;
  const approve = el("button", "primary", tools[run.proposal?.intent] ? "Approve action" : "Submit response");
  const reject = el("button", "secondary", "Reject");
  approve.value = "approve";
  reject.value = "reject";
  form.append(el("label", "", "Review note visible to the requester", note), el("div", "actions", approve, reject));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!event.submitter) return;
    approve.disabled = reject.disabled = true;
    try {
      await api("/runs/" + run.id + "/review",
        {method: "POST", body: {approved: event.submitter?.value === "approve", note: note.value}});
      await loadRun(run.id);
      await refresh();
    } catch (error) {
      showError(error);
      approve.disabled = reject.disabled = false;
    }
  });
  return form;
}

async function refresh() {
  if (!state.user || state.pending) return;
  const user = state.user;
  state.pending = true;
  try {
    const [health, runs, workplace] = await Promise.all([
      api("/health"), api("/runs"), demo ? api("/workplace") : null,
    ]);
    if (state.user !== user) return;
    state.runs = runs;
    if (workplace) renderWorkplace(workplace);
    state.modelReady = health.ready;
    $("#send").disabled = !health.ready;
    $("#model-state").textContent = health.message;
    $("#model-dot").classList.toggle("ready", health.ready);
    renderHistory();
    if (state.view === "admin") {
      // The catalog polls independently of editable policy fields.
      if (Date.now() - (state.lastCatalogPoll ?? 0) > 3500) {
        state.lastCatalogPoll = Date.now();
        await loadDocuments();
      }
    }
    else if (state.view === "review" && !state.selected && state.user.role !== "operator") {
      const next = runs.find((run) => run.status === "review");
      if (next) await loadRun(next.id);
    } else if (state.selected) {
      const current = runs.find((run) => run.id === state.selected);
      if (state.view === "trace" || state.view === "review" || current?.status !== state.active?.status || current?.status === "running") {
        await loadRun(state.selected);
      }
    }
  } catch (error) {
    if (state.user === user) showError(error);
  } finally {
    if (state.user === user) state.pending = false;
  }
}

function renderCorpus(documents) {
  const ready = documents.filter((doc) => doc.status === "ready");
  const byKind = new Map();
  for (const doc of ready) byKind.set(doc.kind, (byKind.get(doc.kind) ?? 0) + doc.chunks);
  const total = [...byKind.values()].reduce((sum, count) => sum + count, 0);
  const stats = el("div", "metrics",
    el("div", "", el("strong", "", String(ready.length)), el("span", "", "Indexed files")),
    el("div", "", el("strong", "", total.toLocaleString()), el("span", "", "Searchable passages")));
  const bars = el("div", "corpus-bars");
  for (const [kind, count] of [...byKind].sort((a, b) => b[1] - a[1])) {
    const gauge = el("progress", "");
    gauge.max = Math.max(...byKind.values());
    gauge.value = count;
    gauge.setAttribute("aria-label", kind);
    bars.append(el("div", "bar", el("span", "", kind), gauge, el("span", "", String(count))));
  }
  $("#corpus-stats").replaceChildren(stats, bars);
}

async function loadDocuments() {
  const user = state.user;
  const data = await api("/admin/documents");
  const {types} = data;
  const documents = data.documents.filter((doc) => (doc.collection === "MX-240 demo") === demo);
  if (state.user !== user || state.view !== "admin") return;
  const signature = JSON.stringify(documents);
  if (signature === state.documentSignature) return;
  state.documentSignature = signature;
  if (!$("#upload-kinds").options.length) {
    $("#upload-kinds").append(...types.map((kind) => el("option", "", kind)));
  }
  renderCorpus(documents);
  const table = el("table", "",
    el("thead", "", el("tr", "", ...["Source", "Collection", "Index", "Passages", ""].map((name) => el("th", "", name)))));
  const rows = el("tbody", "");
  for (const doc of documents) {
    const retry = button(doc.status === "failed" ? "Retry" : "Reindex", async () => {
      try {
        await api("/admin/documents/" + doc.id + "/retry", {method: "POST"});
        await loadDocuments();
      } catch (error) { showError(error); }
    });
    rows.append(el("tr", "", el("td", "", button(doc.name, () => showDocument(doc.id).catch(showError), "text-button"),
      el("small", "muted", doc.kind)), el("td", "", doc.collection),
    el("td", "", el("span", "badge " + doc.status, doc.status), doc.error ? el("small", "muted", doc.error) : ""),
    el("td", "", String(doc.chunks)), el("td", "", ["failed", "ready"].includes(doc.status) ? retry : "")));
  }
  table.append(rows);
  $("#documents").replaceChildren(el("div", "table-wrap", table));
}

async function showDocument(id, start = 0) {
  const user = state.user;
  state.doc = id;
  state.offset = start;
  const {document: doc, chunks, more} = await api("/admin/documents/" + id + "?start=" + start);
  if (state.user !== user || state.view !== "admin" || state.doc !== id || state.offset !== start) return;
  const box = $("#document-detail");
  const close = button("Close", () => { state.doc = null; box.replaceChildren(); });
  const head = el("div", "detail-heading", el("h3", "", doc.name), close);
  const entries = chunks.map((chunk, index) => el("details", "source",
    el("summary", "", chunk.location + " · Passage " + String(start + index + 1)),
    el("p", "source-body", chunk.text)));
  const paging = el("div", "actions");
  if (start) paging.append(button("Previous", () => showDocument(id, start - 30).catch(showError)));
  if (more) paging.append(button("Next", () => showDocument(id, start + 30).catch(showError)));
  box.replaceChildren(head, ...(entries.length ? entries : [el("p", "muted", "No indexed passages yet.")]), paging);
}

function checkbox(label, checked, onChange, disabled = false) {
  const control = el("input", "");
  control.type = "checkbox";
  control.checked = checked;
  control.disabled = disabled;
  control.addEventListener("change", () => onChange(control.checked));
  return el("label", "check-label", control, label);
}

function roleChoices(roles, allowed, setAllowed, fixedAdmin = false) {
  return roles.map((role) => checkbox(role, (fixedAdmin && role === "admin") || allowed.includes(role),
    (checked) => setAllowed(role, checked), fixedAdmin && role === "admin"));
}

function toggleRole(roles, role, checked) {
  return checked ? [...roles, role] : roles.filter((item) => item !== role);
}

async function loadPolicy() {
  const user = state.user;
  const [{policy, roles, tools}, {documents}] = await Promise.all([api("/admin/policy"), api("/admin/documents")]);
  if (state.user !== user || state.view !== "admin") return;
  policy.collections = Object.assign(Object.create(null), policy.collections);
  const thresholdFields = [
    ["threshold", "Laya conflict and evidence-gap confidence"],
    ["draft_threshold", "Minimum support probability for a private draft"],
    ["publish_threshold", "Minimum support probability to release a claim"],
  ].map(([key, title]) => {
    const input = el("input", "");
    input.type = "number";
    input.min = "0";
    input.max = "1";
    input.step = "0.01";
    input.required = true;
    input.value = String(policy[key]);
    return {key, input, label: el("label", "threshold", title, input)};
  });
  const toolSection = el("fieldset", "",
    el("legend", "", "Tools"), el("p", "muted", "Write tools always require approval."));
  for (const [name, [title, mode]] of Object.entries(tools)) {
    const tool = policy.tools[name];
    toolSection.append(el("div", "policy-line", el("strong", "", title),
      checkbox("Enabled", tool.enabled, (value) => { tool.enabled = value; }),
      checkbox("Approval", tool.approval, (value) => { tool.approval = value; }, mode === "write"),
      ...roleChoices(roles, tool.roles, (role, checked) => { tool.roles = toggleRole(tool.roles, role, checked); })));
  }

  const collectionSection = el("fieldset", "", el("legend", "", "Document collections"));
  const names = new Set([...Object.keys(policy.collections), ...documents.map((doc) => doc.collection)]
    .filter((name) => (name === "MX-240 demo") === demo));
  for (const name of [...names].sort()) {
    policy.collections[name] ??= [];
    collectionSection.append(el("div", "policy-line", el("strong", "", name),
      ...roleChoices(roles, policy.collections[name], (role, checked) => {
        policy.collections[name] = toggleRole(policy.collections[name], role, checked);
      }, true)));
  }
  $("#policy-fields").replaceChildren(...thresholdFields.map((field) => field.label), ...(demo ? [toolSection] : []), collectionSection);
  $("#policy-form").onsubmit = async (event) => {
    event.preventDefault();
    try {
      for (const field of thresholdFields) policy[field.key] = Number(field.input.value);
      await api("/admin/policy", {method: "POST", body: policy});
      $("#policy-status").textContent = "Policy saved.";
    } catch (error) { showError(error); }
  };
}

$("#workplace").hidden = !demo;
document.body.classList.toggle("demo-layout", demo);
if (demo) {
  $("#operator-context").textContent = "MX-240 maintenance demo";
  $("#operator-title").textContent = "Ask about an asset";
  $("#operator-description").textContent = "Check a record or request an action in the simulated workplace.";
  $("#login-context").textContent = "Sign in to the MX-240 maintenance demo.";
  $("#question").placeholder = "Ask a question or request a demo action…";
}
$("#upload-form").closest(".card").hidden = demo;
$("#examples").append(...(demo ? examples : []).map(([title, question]) => button(title, () => {
  $("#question").value = question;
  $("#question").focus();
}, "example")));
for (const item of document.querySelectorAll("[data-view]")) {
  item.addEventListener("click", () => selectView(item.dataset.view));
}
$("#new-run").addEventListener("click", () => {
  state.selected = state.active = null;
  $("#question").value = "";
  renderHistory();
  renderActive();
  $("#question").focus();
});
$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button");
  button.disabled = true;
  $("#login-error").textContent = "";
  try {
    const user = await api("/login", {method: "POST", body: Object.fromEntries(new FormData(form))});
    form.elements.password.value = "";
    showWorkspace(user);
  } catch (error) { $("#login-error").textContent = error.message; }
  finally { button.disabled = false; }
});
$("#sign-out").addEventListener("click", async () => {
  try {
    await api("/logout", {method: "POST"});
    showLogin();
  } catch (error) { showError(error); }
});
$("#ask-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  const user = state.user;
  const input = $("#question");
  const submit = $("#send");
  submit.disabled = true;
  try {
    const run = await api("/runs", {method: "POST", body: {question: input.value}});
    if (state.user !== user) return;
    input.value = "";
    state.active = run;
    state.selected = run.id;
    renderActive();
    refresh();
  } catch (error) { showError(error); }
  finally { submit.disabled = !state.modelReady; }
});
$("#upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const user = state.user;
  const submit = form.querySelector("button");
  const {files, kind, collection} = form.elements;
  submit.disabled = true;
  try {
    for (const file of files.files) {
      const params = new URLSearchParams({name: file.name, kind: kind.value, collection: collection.value});
      await api("/admin/documents?" + params, {method: "POST", body: file});
    }
    if (state.user !== user) return;
    $("#upload-status").textContent = "Files submitted. Follow indexing in the catalog.";
    files.value = "";
    await loadDocuments();
    await loadPolicy();
  } catch (error) { showError(error); }
  finally { submit.disabled = false; }
});

try {
  showWorkspace(await api("/me"));
} catch (error) {
  showLogin();
  if (error.status !== 401) $("#login-error").textContent = error.message;
}
setInterval(refresh, 950);
setInterval(() => {
  for (const timer of document.querySelectorAll(".elapsed[data-since]")) {
    const seconds = Math.max(0, Math.floor((Date.now() - Date.parse(timer.dataset.since)) / 1000));
    timer.textContent = Number.isFinite(seconds) ? seconds + " s" : "";
  }
}, 500);
