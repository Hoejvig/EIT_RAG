const $ = (selector) => document.querySelector(selector);
const examples = [
  ["Installed filter", "Which filter was installed on MX-240-A?"],
  ["Missing reading", "What calibrated coolant flow was recorded after the filter change on MX-240-A?"],
  ["Restart review", "Can we authorize a restart of MX-240-A?"],
  ["Demo ticket", "Create a maintenance ticket for MX-240-A. Record that the coolant flow field needs checking."],
];
const labels = {
  running: "Processing", answered: "Answered", insufficient: "Evidence gap", review: "Waiting for review",
  approved: "Reviewed", rejected: "Rejected", blocked: "Blocked",
};
const state = {
  user: null, view: "operator", selected: null, active: null, runs: [], modelReady: false,
  doc: null, offset: 0, documentSignature: null, renderSignature: null, historySignature: null, pending: false,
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
  const response = await fetch("/api" + path, request);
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
    user: null, view: "operator", selected: null, active: null, runs: [], doc: null,
    offset: 0, documentSignature: null, renderSignature: null, historySignature: null, pending: false,
  });
  for (const id of ["operator-result", "document-detail", "documents", "policy-fields", "corpus-stats"]) {
    $("#" + id).replaceChildren();
  }
  $("#question").value = "";
  $("#upload-form").reset();
  $("#upload-status").textContent = "";
  $("#policy-status").textContent = "";
  $("#login-form").reset();
  $("#workspace").hidden = true;
  $("#sign-in").hidden = false;
}

function showWorkspace(user) {
  state.user = user;
  $("#sign-in").hidden = true;
  $("#workspace").hidden = false;
  $("#account-name").textContent = user.team ? user.team + " reviewer" : user.username;
  $('[data-view="trace"]').hidden = user.role === "operator";
  $('[data-view="admin"]').hidden = user.role !== "admin";
  selectView("operator");
  refresh();
}

function selectView(view) {
  state.view = view;
  state.renderSignature = null;
  clearError();
  for (const name of ["operator", "trace", "admin"]) {
    $("#" + name + "-view").hidden = name !== view;
    const tab = $('[data-view="' + name + '"]');
    if (name === view) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  $("#new-run").hidden = view !== "operator";
  $("#history-title").textContent = view === "trace" ? "Runs and reviews" : "Recent requests";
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
  const entries = state.view === "trace" ? state.runs : state.runs.filter((run) => run.owner === state.user?.username);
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
  $("#history").replaceChildren(...(items.length ? items : [el("p", "empty", "No requests yet.")]));
}

async function loadRun(id) {
  state.selected = id;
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
    el("p", "response-message", run.message));
  const sources = new Map(run.sources.map((source) => [source.id, source]));
  for (const claim of run.claims) {
    const source = sources.get(claim.source);
    if (source) response.append(el("div", "claim", el("p", "", claim.text), evidenceCard(source, claim.quote)));
  }
  if (!run.claims.length && run.status !== "running" && run.sources.length) {
    const box = el("div", "evidence", el("h3", "", "Retrieved evidence"));
    box.append(...run.sources.map((source) => evidenceCard(source)));
    response.append(box);
  }
  if (run.team) response.append(el("p", "muted", "Review team · " + run.team));
  if (run.review) response.append(el("div", "review-note", el("strong", "", "Reviewer note"),
    el("p", "", run.review.note)));
  for (const ticket of run.tickets ?? []) response.append(ticketCard(ticket));
  output.replaceChildren(request, response);
}

function traceStage(step, index) {
  const item = el("details", "trace-step");
  const duration = step.ms === undefined ? "" : step.ms.toLocaleString() + " ms";
  item.append(el("summary", "", el("span", "step-index", String(index + 1)),
    el("span", "stage", step.stage), el("span", "stage-summary", step.summary),
    el("span", "muted", duration)));
  const raw = el("pre", "", JSON.stringify(step.details, null, 2));
  const body = el("div", "trace-body");
  if (step.stage === "Retrieval") {
    for (const source of step.details.sources) {
      body.append(el("div", "score-row", el("span", "", "Cosine similarity " + source.similarity.toFixed(3)),
        evidenceCard(source)));
    }
  }
  if (step.stage === "Laya evidence check") {
    const decisions = [...step.details.per_source];
    if (step.details.combined) decisions.push(step.details.combined);
    const list = el("div", "checks");
    for (const decision of decisions) {
      const name = step.details.per_source.includes(decision) ? "Passage " + (decisions.indexOf(decision) + 1) : "Combined";
      list.append(el("div", "check", el("span", "", name), el("strong", "", decision.label),
        el("span", "muted", decision.confidence == null ? "No score" : decision.confidence.toFixed(3))));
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
  const steps = el("div", "trace-flow", ...(run.events ?? []).map(traceStage));
  output.replaceChildren(header, steps);
  if (run.status === "review" && run.owner !== state.user.username &&
      (state.user.role === "admin" || state.user.team === run.team)) {
    output.append(reviewForm(run));
  }
}

function reviewForm(run) {
  const form = el("form", "card stack", el("h2", "", "Review request"));
  for (const source of run.sources) form.append(evidenceCard(source));
  if (run.proposal) {
    const proposal = run.proposal;
    form.append(el("div", "proposal", el("strong", "", "Proposed intent · " + proposal.intent),
      el("p", "", [proposal.asset, proposal.summary].filter(Boolean).join(" · "))));
  }
  const note = el("textarea", "");
  note.rows = 3;
  note.required = true;
  note.maxLength = 1500;
  const approve = el("button", "primary", "Approve");
  const reject = el("button", "secondary", "Reject");
  approve.value = "approve";
  reject.value = "reject";
  form.append(el("label", "", "Review note visible to the requester", note), el("div", "actions", approve, reject));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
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
    const [health, runs] = await Promise.all([api("/health"), api("/runs")]);
    if (state.user !== user) return;
    state.runs = runs;
    state.modelReady = health.ready;
    $("#send").disabled = !health.ready;
    $("#model-state").textContent = health.message;
    $("#model-dot").classList.toggle("ready", health.ready);
    renderHistory();
    if (state.view === "admin") await loadDocuments();
    else if (state.selected) {
      const current = runs.find((run) => run.id === state.selected);
      if (state.view === "trace" || current?.status !== state.active?.status || current?.status === "running") {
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
  const {documents, types} = await api("/admin/documents");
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
  const threshold = el("input", "");
  threshold.type = "number";
  threshold.min = "0";
  threshold.max = "1";
  threshold.step = "0.01";
  threshold.required = true;
  threshold.value = String(policy.threshold);
  const thresholdField = el("label", "threshold", "Laya confidence threshold", threshold);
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
  const names = new Set([...Object.keys(policy.collections), ...documents.map((doc) => doc.collection)]);
  for (const name of [...names].sort()) {
    policy.collections[name] ??= [];
    collectionSection.append(el("div", "policy-line", el("strong", "", name),
      ...roleChoices(roles, policy.collections[name], (role, checked) => {
        policy.collections[name] = toggleRole(policy.collections[name], role, checked);
      }, true)));
  }
  $("#policy-fields").replaceChildren(thresholdField, toolSection, collectionSection);
  $("#policy-form").onsubmit = async (event) => {
    event.preventDefault();
    try {
      policy.threshold = Number(threshold.value);
      await api("/admin/policy", {method: "POST", body: policy});
      $("#policy-status").textContent = "Policy saved.";
    } catch (error) { showError(error); }
  };
}

$("#examples").append(...examples.map(([title, question]) => button(title, () => {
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
setInterval(refresh, 2100);
