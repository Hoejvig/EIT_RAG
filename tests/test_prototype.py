"""Regression tests for evidence and role gates, using scripted model replies."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prototype import agent, server, store
from prototype.ollama import ModelError, Ollama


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
        return {"label": label, "confidence": 0.96, "input_tokens": 150, "model": "scripted-laya"}

    def chat(self, system, state, schema):
        if "request" in state:
            request = state["request"].lower()
            intent = "question"
            if "create a maintenance ticket" in request:
                intent = "create_ticket"
            elif "find tickets" in request:
                intent = "find_tickets"
            return {"intent": intent, "team": "Maintenance", "asset": "MX-240-A",
                    "summary": "Verify the coolant flow field"}, {"thinking_requested": True}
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

    def run_case(self, question):
        return agent.execute_request(agent.new_run("operator", question), self.models)

    def login(self, username):
        status, _, headers = request("POST", "/api/login",
                                     {"username": username, "password": server.PASSWORDS[username]})
        self.assertEqual(status, 200)
        return headers.split(b"eit_session=", 1)[1].split(b";", 1)[0].decode()

    def test_actual_part_over_higher_ranked_procedure(self):
        run = self.run_case("Which filter was installed on MX-240-A?")
        self.assertEqual(run["sources"][0]["kind"], "Procedure")
        self.assertEqual(run["status"], "answered")
        self.assertIn("FR-22B", run["claims"][0]["text"])
        self.assertNotIn("similarity", server.view_run(run, False)["sources"][0])
        self.assertEqual(server.view_run(run, False)["sources"][0]["location"], "Page 1")

    def test_blank_measurement_stays_unanswered(self):
        run = self.run_case("What calibrated coolant flow was recorded on MX-240-A?")
        self.assertEqual(run["status"], "insufficient")
        self.assertFalse(run["claims"])
        self.assertTrue(any(source["flags"] for source in run["sources"]))

    def test_unsupported_claim_and_exact_quote(self):
        with patch.object(self.models, "decide", return_value={
            "label": "supports", "confidence": 0.51, "input_tokens": 100,
        }):
            run = self.run_case("Which filter was installed on MX-240-A?")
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
        run = self.run_case("Create a maintenance ticket for MX-240-A. Verify the coolant flow field.")
        route = f"/api/runs/{run['id']}/review"
        decision = {"approved": True, "note": "Confirmed asset and ticket details."}
        operator, quality, maintenance = (self.login(name) for name in ("operator", "quality", "maintenance"))
        self.assertEqual(request("POST", route, decision, operator)[0], 403)
        self.assertEqual(request("POST", route, decision, quality)[0], 404)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0], 0)

        status, reviewed, _ = request("POST", route, decision, maintenance)
        self.assertEqual(status, 200)
        self.assertIn("ticket", reviewed)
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
        self.assertEqual(request("GET", f"/api/runs/{run['id']}", token=operator)[0], 404)
        self.assertEqual(self.run_case("Which filter was installed on MX-240-A?")["sources"], [])
        self.assertEqual(request("POST", "/api/logout", token=admin, application=False)[0], 403)

    def test_disabled_tool_cannot_execute_a_pending_approval(self):
        run = self.run_case("Create a maintenance ticket for MX-240-A. Verify the coolant flow field.")
        admin = self.login("admin")
        _, config, _ = request("GET", "/api/admin/policy", token=admin)
        config["policy"]["tools"]["create_ticket"]["enabled"] = False
        self.assertEqual(request("POST", "/api/admin/policy", config["policy"], admin)[0], 200)
        route = f"/api/runs/{run['id']}/review"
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

    def test_ollama_wire_shapes(self):
        ollama = Ollama()
        with patch.object(ollama, "request", return_value={
            "message": {"content": '{"claims":[]}', "thinking": "trace"}, "eval_count": 5,
        }) as call:
            value, metrics = ollama.chat("system", {}, agent.ANSWER_SCHEMA)
            self.assertEqual(value, {"claims": []})
            self.assertTrue(call.call_args.args[1]["think"])
            self.assertTrue(metrics["thinking_returned"])
        with patch.object(ollama, "request", return_value={
            "answers": {"evidence": {"choice": "supports", "confidence": 0.91}},
        }) as call:
            self.assertEqual(ollama.decide("text", "judge", agent.EVIDENCE_LABELS)["confidence"], 0.91)
            self.assertEqual(call.call_args.args[0], "/v1/systemone")


if __name__ == "__main__":
    unittest.main()
