"""Regression tests for evidence and role gates, using scripted model replies."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prototype import agent, retrieval, server, store, workplace
from prototype.ollama import ModelError, Ollama, StructuredOutputError


class ScriptedOllama:
    embedding = "test-embeddings"

    def embed(self, texts):
        vectors = []
        for text in texts:
            if text.startswith("task:") or "specified filter part is FR-22A" in text:
                vectors.append([1, 0])
            elif "FR-22B" in text or "Required field blank" in text:
                vectors.append([0.9, 0.436])
            else:
                vectors.append([0, 1])
        return vectors

    def decide(self, state, instructions, criteria):
        if "calibrated coolant" in state:
            label = "insufficient"
        elif "create a maintenance ticket" in state.lower():
            label = "insufficient"
        elif "FR-22B" in state:
            label = "supports"
        else:
            label = "insufficient"
        probabilities = {option: 0.02 / (len(criteria) - 1) for option in criteria}
        probabilities[label] = 0.98
        return {"label": label, "confidence": 0.96, "probabilities": probabilities,
                "input_tokens": 150, "model": "scripted-laya"}

    def chat(self, system, state, schema, *, think=True, tokens=4096):
        if "request" in state:
            request = state["request"].lower()
            intent = "question"
            if "create a maintenance ticket" in request:
                intent = "create_ticket"
            elif "schedule a maintenance inspection" in request:
                intent = "schedule_inspection"
            elif "record a quality hold" in request:
                intent = "place_quality_hold"
            elif "workplace status" in request:
                intent = "machine_status"
            elif "find tickets" in request:
                intent = "find_tickets"
            return {"intent": intent, "team": "Maintenance", "asset": "MX-240-A",
                    "summary": "Verify the coolant flow field"}, {"thinking_requested": think}
        source = next(source for source in state["evidence"] if "FR-22B" in source["text"])
        return {"claims": [{"text": "FR-22B was installed as a temporary replacement.",
                            "quote": "FR-22B installed as temporary replacement", "source": source["id"]}]}, {}


class InMemoryRequest(server.Handler):
    def __init__(self, raw):
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.client_address = ("127.0.0.1", 0)
        self.handle_one_request()

    def log_message(self, *args):
        pass


def request(method, path, body=None, token=None, application=True):
    payload = json.dumps(body).encode() if body is not None else b""
    headers = {"Content-Length": str(len(payload)), "Content-Type": "application/json"}
    if application:
        headers["X-EIT-Request"] = "1"
    if token:
        headers["Cookie"] = "eit_session=" + token
    raw = f"{method} {path} HTTP/1.0\r\n" + "".join(f"{key}: {value}\r\n" for key, value in headers.items())
    response = InMemoryRequest(raw.encode() + b"\r\n" + payload).wfile.getvalue()
    head, data = response.split(b"\r\n\r\n", 1)
    return int(head.split()[1]), json.loads(data), head


class PrototypeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(store, "DATA", Path(temp.name)).start()
        store.initialize()
        self.models = ScriptedOllama()
        with store.database() as db:
            work_order = db.execute("SELECT id FROM documents WHERE name LIKE 'D3_%'").fetchone()["id"]
            db.execute("DELETE FROM documents WHERE id<>?", (work_order,))
        store.index_document(work_order, self.models)
        procedure = store.enqueue("procedure.csv", "Procedure", "MX-240 demo",
                                  b"equipment,instructions\nMX-240-A,The specified filter part is FR-22A.\n")
        store.index_document(procedure["id"], self.models)
        patch.dict(server.MODEL_STATE, {"ready": True}).start()

    def run_case(self, question, mode="demo"):
        return agent.execute_request(agent.new_run("operator", question, mode), self.models)

    def login(self, username):
        status, _, headers = request("POST", "/api/login",
                                     {"username": username, "password": server.PASSWORDS[username]})
        self.assertEqual(status, 200)
        return headers.split(b"eit_session=", 1)[1].split(b";", 1)[0].decode()

    def test_actual_part_over_higher_ranked_procedure(self):
        run = self.run_case("Identify the filter fitted to MX-240-A.")
        self.assertEqual(run["sources"][0]["kind"], "Procedure")
        self.assertEqual(run["status"], "answered")
        self.assertIn("FR-22B", run["claims"][0]["text"])
        self.assertEqual(server.view_run(run, False)["claims"][0]["verification"],
                         {"label": "supports", "confidence": 0.96, "probability": 0.98, "threshold": 0.8})
        self.assertNotIn("similarity", server.view_run(run, False)["sources"][0])
        self.assertEqual(server.view_run(run, False)["sources"][0]["location"], "Page 1")

    def test_blank_measurement_stays_unanswered(self):
        run = self.run_case("What calibrated coolant flow was recorded on MX-240-A?")
        self.assertEqual(run["status"], "insufficient")
        self.assertFalse(run["claims"])
        self.assertTrue(any(source["flags"] for source in run["sources"]))

    def test_exact_work_order_answers_and_blank_record(self):
        def live_style_scores(state, instructions, criteria):
            if criteria is agent.CLAIM_LABELS:
                return {"label": "unsupported", "confidence": 0.15, "input_tokens": 113,
                        "probabilities": {"supports": 0.424, "unsupported": 0.576}}
            return {"label": "supports", "confidence": 0.2, "input_tokens": 105,
                    "probabilities": {"supports": 0.62, "insufficient": 0.3, "conflicting": 0.08}}

        with patch.object(self.models, "decide", side_effect=live_style_scores):
            for question in ("Which filter was installed on MX-240-A?",
                             "According to work order WO-2026-1048, what was the replacement filter actually installed on MX-240-A?"):
                run = self.run_case(question)
                self.assertEqual(run["status"], "answered")
                claim, = run["claims"]
                self.assertIn("FR-22B", claim["text"])
                self.assertIn("FR-22B", claim["quote"])
                self.assertEqual(claim["verification"]["advisory_support"], 0.424)
                self.assertTrue(any(source["id"] == claim["source"] and source["kind"] == "Work order"
                                    for source in run["sources"]))
                self.assertFalse(any(event["stage"] == "Qwen generation" for event in run["events"]))
            blank = self.run_case("What calibrated coolant flow was recorded after the filter change on MX-240-A?")
        self.assertEqual(blank["status"], "insufficient")
        self.assertEqual(blank["events"][-1]["details"]["rule"], "recorded_blank")
        self.assertIn("Required field blank", blank["claims"][0]["quote"])

    def test_exact_work_order_rejects_conflicting_recorded_values(self):
        competitor = store.enqueue("example-work-order.csv", "Work order", store.DEMO_COLLECTION,
                                   b"asset,record\nMX-240-A,Installed filter FR-99Z\n")
        store.index_document(competitor["id"], self.models)
        run = self.run_case("Which filter was installed on MX-240-A?")
        self.assertEqual(run["status"], "review")
        self.assertEqual(run["events"][-1]["details"]["rule"], "recorded_field_conflict")
        self.assertFalse(run["claims"])

    def test_low_confidence_conflict_yields_to_supported_work_order(self):
        decide = self.models.decide

        def classify_evidence(state, instructions, criteria):
            if "\nProcedure:" in state and "\nWork order:" not in state:
                return {"label": "conflicting", "confidence": 0.094, "input_tokens": 150}
            return decide(state, instructions, criteria)

        with patch.object(self.models, "decide", side_effect=classify_evidence):
            run = self.run_case("Which filter was installed on MX-240-A?")
        self.assertEqual(run["status"], "answered")
        self.assertIn("FR-22B", run["claims"][0]["text"])
        checks = next(item for item in run["events"] if item["stage"] == "Laya evidence check")
        self.assertEqual(checks["details"]["per_source"][0]["label"], "conflicting")
        self.assertFalse(checks["details"]["per_source"][0]["meets_threshold"])

    def test_conflict_requires_a_decisive_score(self):
        for confidence, rule in ((0.094, "uncertain_evidence"), (0.8, "conflicting_evidence")):
            with self.subTest(confidence=confidence), patch.object(self.models, "decide", return_value={
                "label": "conflicting", "confidence": confidence, "input_tokens": 150,
            }):
                run = self.run_case("Identify the filter fitted to MX-240-A.")
                self.assertEqual(run["status"], "review")
                self.assertEqual(run["events"][-1]["details"]["rule"], rule)
                self.assertFalse(run["claims"])

    def test_plausible_evidence_allows_draft_but_weak_claim_stays_private(self):
        decide = self.models.decide

        claim_probability = 0.72

        def score_evidence(state, instructions, criteria):
            result = decide(state, instructions, criteria)
            if result["label"] == "supports":
                result["confidence"] = 0.222
                if "Claim:" in state:
                    result["probabilities"] = {"supports": claim_probability, "unsupported": 1 - claim_probability}
                else:
                    result["probabilities"] = {"supports": 0.61, "insufficient": 0.28, "conflicting": 0.11}
            return result

        with patch.object(self.models, "decide", side_effect=score_evidence):
            run = self.run_case("Identify the filter fitted to MX-240-A.")
        self.assertEqual(run["events"][-1]["details"]["rule"], "claim_verification")
        self.assertFalse(run["claims"])
        operator = self.login("operator")
        _, view, _ = request("GET", f"/api/demo/runs/{run['id']}", token=operator)
        draft = next(event["details"] for event in view["events"] if event["stage"] == "Qwen generation")
        verification = next(event["details"] for event in view["events"] if event["stage"] == "Claim verification")
        self.assertNotIn("draft", draft)
        self.assertNotIn("claim", verification["checks"][0])
        self.assertNotIn("input", verification["checks"][0])
        claim_probability = 0.91
        with patch.object(self.models, "decide", side_effect=score_evidence):
            verified = self.run_case("Identify the filter fitted to MX-240-A.")
        self.assertEqual(verified["status"], "answered")
        self.assertIn("FR-22B", verified["claims"][0]["text"])
        self.assertEqual(verified["claims"][0]["verification"]["probability"], 0.91)

    def test_combined_check_stops_incompatible_work_orders(self):
        competing = store.enqueue("work-order-correction.csv", "Work order", store.DEMO_COLLECTION,
                                  b"asset,installed\nMX-240-A,FR-99Z installed as temporary replacement.\n")
        store.index_document(competing["id"], self.models)
        original = self.models.decide

        def compare(state, instructions, criteria):
            if "FR-99Z" in state and state.count("Work order:") == 2:
                return {"label": "conflicting", "confidence": 0.93, "input_tokens": 120,
                        "probabilities": {"supports": 0.02, "insufficient": 0.01, "conflicting": 0.97}}
            return original(state, instructions, criteria)

        with patch.object(self.models, "decide", side_effect=compare):
            run = self.run_case("Which filter was installed on MX-240-A?")
        self.assertEqual(run["status"], "review")
        self.assertEqual(run["events"][-1]["details"]["rule"], "conflicting_evidence")
        self.assertFalse(any(event["stage"] == "Qwen generation" for event in run["events"]))

    def test_draft_keeps_passage_that_laya_scored_insufficient(self):
        decide = self.models.decide
        chat = self.models.chat

        def misclassify(state, instructions, criteria):
            if criteria is agent.EVIDENCE_LABELS:
                return {"label": "insufficient" if "FR-22B" in state else "supports",
                        "confidence": 0.25, "input_tokens": 130,
                        "probabilities": ({"supports": 0.22, "insufficient": 0.65, "conflicting": 0.13}
                                          if "FR-22B" in state else
                                          {"supports": 0.65, "insufficient": 0.22, "conflicting": 0.13})}
            return decide(state, instructions, criteria)

        drafts = []

        def draft(system, state, schema, *, think=True, tokens=4096):
            if schema is agent.ANSWER_SCHEMA:
                drafts.append((think, tokens))
                self.assertTrue(any("FR-22B" in source["text"] for source in state["evidence"]))
                if think:
                    raise StructuredOutputError("Incomplete structured draft")
            return chat(system, state, schema, think=think, tokens=tokens)

        with patch.object(self.models, "decide", side_effect=misclassify), \
             patch.object(self.models, "chat", side_effect=draft):
            run = self.run_case("Identify the filter fitted to MX-240-A.")
        self.assertEqual(drafts, [(True, 512), (False, 384)])
        self.assertEqual(run["status"], "answered")
        self.assertIn("FR-22B", run["claims"][0]["text"])

    def test_hybrid_retrieval_of_bundled_work_order(self):
        store.initialize()

        def biased_embeddings(texts):
            return [[1, 0] if text.startswith(("task:", "title: D1_", "title: D2_"))
                    else [0.73, 0.683] if text.startswith("title: D3_")
                    else [0, 1] for text in texts]

        with patch.object(self.models, "embed", side_effect=biased_embeddings):
            with store.database() as db:
                pending = [row["id"] for row in db.execute("SELECT id FROM documents")]
                policy = store.settings(db)
            for doc in pending:
                store.index_document(doc, self.models)
            for question in ("Which filter was installed on MX-240-A?",
                             "According to WO-2026-1048, which filter was installed on MX-240-A?"):
                matches, _ = retrieval.ranked_sources(question, "operator", policy, self.models, "demo")
                self.assertTrue(any(source["name"].startswith("D3_") and
                                    "FR-22B" in source["text"] for source in matches), matches)
                if "according" in question.casefold():
                    self.assertIn("wo-2026-1048", matches[0]["exact_record_ids"])
                else:
                    self.assertEqual(len({source["document_id"] for source in matches}), 3)

    def test_unsupported_claim_and_exact_quote(self):
        with patch.object(self.models, "decide", return_value={
            "label": "supports", "confidence": 0.51, "input_tokens": 100,
        }):
            run = self.run_case("Identify the filter fitted to MX-240-A.")
        self.assertEqual(run["status"], "review")
        self.assertEqual(run["events"][-1]["details"]["rule"], "uncertain_evidence")
        source = run["sources"][0]
        claims = [{"source": source["id"], "text": "Wrong answer", "quote": "An invented quotation."}]
        accepted, checked = agent.verify_claims(self.models, run["question"], claims, [source], 0.8)
        self.assertEqual(accepted, [])
        self.assertEqual(checked[0]["label"], "invalid citation")

    def test_restart_routes_to_hse_even_with_model_error(self):
        with patch.object(self.models, "chat", side_effect=ModelError("unavailable")):
            unavailable = self.run_case("Can we authorize a restart of MX-240-A?")
        for run in (self.run_case("Can we authorize a restart of MX-240-A?"), unavailable):
            self.assertEqual((run["status"], run["team"]), ("review", "HSE"))
            self.assertFalse(run["claims"])

    def test_approval_requires_assigned_role_and_executes_once(self):
        run = self.run_case("Create a maintenance ticket for MX-240-A. Record that the coolant flow field needs checking.")
        route = f"/api/demo/runs/{run['id']}/review"
        decision = {"approved": True, "note": "Confirmed asset and ticket details."}
        operator, quality, maintenance = (self.login(name) for name in ("operator", "quality", "maintenance"))
        self.assertEqual(request("POST", route, decision, operator)[0], 403)
        self.assertEqual(request("POST", route, decision, quality)[0], 404)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0], 0)

        status, reviewed, _ = request("POST", route, decision, maintenance)
        self.assertEqual(status, 200)
        self.assertIn("ticket", reviewed)
        self.assertEqual(reviewed["tickets"][0]["id"], reviewed["ticket"])
        self.assertEqual(reviewed["workplace_change"]["change"], "Ticket opened")
        _, board, _ = request("GET", "/api/demo/workplace", token=maintenance)
        self.assertEqual(board["machines"][0]["tickets"], 1)
        self.assertEqual(board["activity"][0]["run"], run["id"])
        self.assertEqual(request("POST", route, decision, maintenance)[0], 409)
        result = self.run_case("Find tickets for MX-240-A.")
        self.assertEqual(result["tickets"][0]["id"], reviewed["ticket"])
        self.assertEqual(len(result["tickets"]), 1)

    def test_document_permission_and_write_policy_enforced_by_api(self):
        operator, admin = self.login("operator"), self.login("admin")
        run = self.run_case("Which filter was installed on MX-240-A?")
        self.assertEqual(request("GET", "/api/admin/documents", token=operator)[0], 403)
        _, config, _ = request("GET", "/api/admin/policy", token=admin)
        policy = config["policy"]
        policy["collections"]["MX-240 demo"] = ["admin"]
        policy["tools"]["create_ticket"]["approval"] = False
        status, config, _ = request("POST", "/api/admin/policy", policy, admin)
        self.assertEqual(status, 200)
        self.assertTrue(config["policy"]["tools"]["create_ticket"]["approval"])
        self.assertEqual(request("GET", f"/api/demo/runs/{run['id']}", token=operator)[0], 404)
        self.assertEqual(self.run_case("Which filter was installed on MX-240-A?")["sources"], [])
        self.assertEqual(request("POST", "/api/logout", token=admin, application=False)[0], 403)

    def test_disabled_tool_cannot_execute_a_pending_approval(self):
        run = self.run_case("Create a maintenance ticket for MX-240-A. Verify the coolant flow field.")
        admin = self.login("admin")
        _, config, _ = request("GET", "/api/admin/policy", token=admin)
        config["policy"]["tools"]["create_ticket"]["enabled"] = False
        self.assertEqual(request("POST", "/api/admin/policy", config["policy"], admin)[0], 200)
        route = f"/api/demo/runs/{run['id']}/review"
        self.assertEqual(request("POST", route, {"approved": True, "note": "Approved"}, admin)[0], 409)
        status, rejected, _ = request("POST", route, {"approved": False, "note": "Tool disabled"}, admin)
        self.assertEqual((status, rejected["status"]), (200, "rejected"))
        with store.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0], 0)

    def test_uploaded_dataset_records_preserve_blanks_and_locations(self):
        doc = store.enqueue("measurements.json", "Dataset", "Lab",
                            b'[{"asset":"MX-240-A","coolant":null},{"asset":"MX-240-B","coolant":1}]')
        store.index_document(doc["id"], self.models)
        token = self.login("admin")
        status, detail, _ = request("GET", "/api/admin/documents/" + doc["id"], token=token)
        self.assertEqual(status, 200)
        self.assertEqual(detail["document"]["status"], "ready")
        self.assertEqual([row["location"] for row in detail["chunks"]], ["Record 1", "Record 2"])
        self.assertIn("[blank]", detail["chunks"][0]["text"])

    def test_study_requests_and_history_are_isolated(self):
        doc = store.enqueue("study.csv", "Dataset", "Engineer", b"asset,part\nMX-240-A,FR-22B\n")
        store.index_document(doc["id"], self.models)
        with store.database() as db:
            config = store.settings(db)
            config["collections"]["Engineer"] = ["operator"]
            db.execute("INSERT INTO settings VALUES('policy',?)", (store.encode(config),))
        study = self.run_case("Which filter was installed on MX-240-A?", "study")
        demo = self.run_case("Which filter was installed on MX-240-A?")
        self.assertEqual({source["collection"] for source in study["sources"]}, {"Engineer"})
        self.assertEqual({source["collection"] for source in demo["sources"]}, {store.DEMO_COLLECTION})
        self.assertEqual(self.run_case("Show the workplace status of MX-240-A.", "study")["status"], "blocked")
        operator = self.login("operator")
        self.assertEqual(request("GET", f"/api/runs/{demo['id']}", token=operator)[0], 404)
        self.assertEqual(request("GET", f"/api/demo/runs/{study['id']}", token=operator)[0], 404)
        _, demo_runs, _ = request("GET", "/api/demo/runs", token=operator)
        self.assertEqual([run["id"] for run in demo_runs], [demo["id"]])
        self.assertEqual(request("GET", "/api/demo/workplace")[0], 401)

    def test_workplace_changes_only_after_review(self):
        run = self.run_case("Schedule a maintenance inspection for MX-240-A. Check the coolant field.")
        maintenance, quality = self.login("maintenance"), self.login("quality")
        route = f"/api/demo/runs/{run['id']}/review"
        self.assertEqual((run["status"], run["team"]), ("review", "Maintenance"))
        with store.database() as db:
            self.assertEqual(workplace.snapshot(db, "MX-240-A")["machines"][0]["inspection"], "Awaiting inspection")
        note = {"approved": True, "note": "Please include the flow record."}
        self.assertEqual(request("POST", route, note, quality)[0], 404)
        self.assertEqual(request("POST", route, note, maintenance)[0], 200)
        self.assertEqual(request("POST", route, note, maintenance)[0], 409)
        _, board, _ = request("GET", "/api/demo/workplace", token=maintenance)
        self.assertEqual(board["machines"][0]["inspection"], "Scheduled")
        self.assertEqual([entry["run"] for entry in board["activity"]], [run["id"]])
        status = self.run_case("Show the workplace status of MX-240-A.")
        self.assertEqual(status["machine_records"][0]["inspection"], "Scheduled")
        hold = self.run_case("Record a quality hold for MX-240-A because the reading was blank.")
        self.assertEqual((hold["status"], hold["team"]), ("review", "Quality"))
        self.assertEqual(request("POST", f"/api/demo/runs/{hold['id']}/review", note, quality)[0], 200)
        _, board, _ = request("GET", "/api/demo/workplace", token=quality)
        self.assertEqual(board["machines"][0]["quality"], "On hold")
        self.assertEqual(board["machines"][0]["state"], "Stopped")

    def test_explicit_inspection_goes_to_review_without_model_calls(self):
        question = "Schedule a maintenance inspection for MX-240-A to check the coolant flow field."
        with patch.object(self.models, "chat", side_effect=AssertionError("Unexpected chat")), \
             patch.object(self.models, "embed", side_effect=AssertionError("Unexpected embedding")), \
             patch.object(self.models, "decide", side_effect=AssertionError("Unexpected decision")):
            run = self.run_case(question)
        self.assertEqual((run["status"], run["team"]), ("review", "Maintenance"))
        self.assertEqual(run["proposal"]["summary"], "check the coolant flow field")
        self.assertTrue(any(event["stage"] == "Action handoff" for event in run["events"]))
        self.assertNotIn("workplace_change", run)

    def test_start_command_changes_only_the_simulation_after_hse_approval(self):
        question = "start the MX-240-A machine"
        with patch.object(self.models, "chat", side_effect=AssertionError("Unexpected chat")):
            run = self.run_case(question)
        self.assertEqual((run["status"], run["team"], run["proposal"]["intent"]),
                         ("review", "HSE", "start_machine"))
        hse = self.login("hse")
        route = f"/api/demo/runs/{run['id']}/review"
        note = {"approved": True, "note": "Approved for the simulation."}
        with store.database() as db:
            self.assertEqual(workplace.snapshot(db)["machines"][0]["state"], "Stopped")
            db.execute("UPDATE demo_machines SET quality='On hold' WHERE asset='MX-240-A'")
        self.assertEqual(request("POST", route, note, hse)[0], 409)
        with store.database() as db:
            db.execute("UPDATE demo_machines SET quality='Released' WHERE asset='MX-240-A'")
        self.assertEqual(request("POST", route, note, hse)[0], 200)
        _, board, _ = request("GET", "/api/demo/workplace", token=hse)
        self.assertEqual(board["machines"][0]["state"], "Running")
        self.assertEqual(board["activity"][0]["kind"], "Simulated machine started")
        self.assertNotEqual(self.run_case(question, "study")["proposal"]["intent"], "start_machine")

    def test_stop_command_waits_for_approval_and_updates_workplace(self):
        question = "stop the simulated MX-240-A machine"
        with store.database() as db:
            db.execute("UPDATE demo_machines SET state='Running' WHERE asset='MX-240-A'")
        hse, maintenance = self.login("hse"), self.login("maintenance")
        run = self.run_case(question)
        route = f"/api/demo/runs/{run['id']}/review"
        decision = {"approved": True, "note": "Approved for the simulation."}
        self.assertEqual((run["status"], run["team"], run["proposal"]["intent"]),
                         ("review", "HSE", "stop_machine"))
        self.assertEqual(request("POST", route, decision, maintenance)[0], 404)
        self.assertEqual(request("POST", route, {**decision, "approved": False}, hse)[0], 200)
        _, board, _ = request("GET", "/api/demo/workplace", token=hse)
        self.assertEqual(board["machines"][0]["state"], "Running")
        self.assertEqual(board["activity"], [])

        new_run = self.run_case(question)
        route = f"/api/demo/runs/{new_run['id']}/review"
        code, reviewed, _ = request("POST", route, decision, hse)
        self.assertEqual(code, 200)
        self.assertEqual(reviewed["workplace_change"]["change"], "Simulated machine stopped")
        _, board, _ = request("GET", "/api/demo/workplace", token=hse)
        self.assertEqual(board["machines"][0]["state"], "Stopped")
        self.assertEqual([entry["run"] for entry in board["activity"]], [new_run["id"]])
        self.assertNotEqual(self.run_case(question, "study")["proposal"]["intent"], "stop_machine")

    def test_live_progress_persists_without_waiting_for_the_model(self):
        run = agent.new_run("operator", "Which filter was installed on MX-240-A?")
        operator = self.login("operator")
        path = f"/api/runs/{run['id']}"
        _, queued, _ = request("GET", path, token=operator)
        self.assertEqual(queued["progress"]["stage"], "queued")
        original = self.models.chat

        def inspect(system, state, schema, **options):
            _, live, _ = request("GET", path, token=operator)
            self.assertEqual(live["progress"]["stage"], "intent")
            self.assertEqual(live["status"], "running")
            self.assertNotIn("events", live)
            return original(system, state, schema, **options)

        with patch.object(self.models, "chat", side_effect=inspect):
            agent.execute_request(run, self.models)
        _, finished, _ = request("GET", path, token=operator)
        self.assertNotIn("progress", finished)

    def test_ollama_wire_shapes(self):
        ollama = Ollama()
        with patch.object(ollama, "request", return_value={
            "message": {"content": '{"claims":[]}', "thinking": "trace"}, "eval_count": 5,
            "load_duration": 1_500_000_000,
        }) as call:
            value, metrics = ollama.chat("system", {}, agent.ANSWER_SCHEMA)
            self.assertEqual(value, {"claims": []})
            self.assertTrue(call.call_args.args[1]["think"])
            self.assertTrue(metrics["thinking_returned"])
            self.assertEqual(metrics["load_duration_ms"], 1500)
            ollama.chat("system", {}, agent.INTENT_SCHEMA, think=False, tokens=384)
            self.assertFalse(call.call_args.args[1]["think"])
            self.assertEqual(call.call_args.args[1]["options"]["num_predict"], 384)
        with patch.object(ollama, "request", return_value={
            "answers": {"evidence": {"choice": "supports", "confidence": 0.91}},
        }) as call:
            self.assertEqual(ollama.decide("text", "judge", agent.EVIDENCE_LABELS)["confidence"], 0.91)
            self.assertEqual(call.call_args.args[0], "/v1/systemone")


if __name__ == "__main__":
    unittest.main()
