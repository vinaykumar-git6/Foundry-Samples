"""Tests for app.py: request validation, response summarizing and the HTTP contract (no Azure calls)."""

import json
import threading
import unittest
import urllib.error
import urllib.request

import app

CONFIG = {
    "foundryProject": "https://x.services.ai.azure.com/api/projects/p",     "agentName": "test-agent",
        "agentIdentityAppId": "11111111-1111-1111-1111-111111111111",
    "mcpServerUrl": "https://apim.example.net/learn-mcp/api/mcp", "mcpAudience": "https://apim.example.net/learn-mcp/api/mcp",
    "mcpAppRole": "Tools.Read.All",
}


class ToolUserError(Exception):
    status_code = 400
    body = {"code": "tool_user_error", "message": "A user error occurred while executing a tool call."}


class SummarizeTests(unittest.TestCase):
    def test_success_needs_a_successful_mcp_call(self):
        result = app.summarize_response({"status": "completed", "output": [
            {"type": "mcp_call", "name": "microsoft_docs_search", "arguments": "{\"query\":\"apim\"}", "output": "[]"},
            {"type": "message", "content": [{"type": "output_text", "text": "APIM is a gateway."}]},
        ]})
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "APIM is a gateway.")

    def test_answer_without_tool_call_is_flagged(self):
        result = app.summarize_response({"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "From memory."}]}]})
        self.assertEqual(result["status"], "no_tool_evidence")

    def test_mcp_error_in_output_is_detected(self):
        result = app.summarize_response({"status": "completed", "output": [
            {"type": "mcp_call", "name": "microsoft_docs_search", "output": json.dumps({"isError": True})}]})
        self.assertEqual(result["status"], "tool_error")
        self.assertTrue(result["tools"][0]["error"])


class QuestionTests(unittest.TestCase):
    def test_rejects_empty_too_long_and_extra_fields(self):
        for payload in ({"question": "  "}, {"question": "x" * (app.MAX_QUESTION + 1)}, {"question": "q", "x": 1}, ["q"]):
            with self.assertRaises(app.QuestionError):
                app.parse_question(payload)

    def test_strips_question(self):
        self.assertEqual(app.parse_question({"question": "  hi  "}), "hi")


class HttpTests(unittest.TestCase):
    def start(self, invoke):
        server = app.create_server(CONFIG, port=0, invoke=invoke)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def post(self, port, body, origin=None):
        request = urllib.request.Request(
            f"http://localhost:{port}/api/ask", data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "Origin": origin or f"http://localhost:{port}"})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_ask_passes_question_and_returns_result(self):
        seen = []
        port = self.start(lambda config, q: seen.append(q) or {"status": "success", "answer": "ok", "tools": []})
        status, body = self.post(port, {"question": "What is APIM?"})
        self.assertEqual((status, body["answer"], seen), (200, "ok", ["What is APIM?"]))
        self.assertIn("seconds", body)

    def test_cross_origin_post_is_rejected(self):
        port = self.start(lambda config, q: self.fail("must not call the agent"))
        status, _ = self.post(port, {"question": "x"}, origin="https://evil.example")
        self.assertEqual(status, 403)

    def test_tool_user_error_explains_missing_app_role(self):
        def invoke(config, q):
            raise ToolUserError()
        port = self.start(invoke)
        status, body = self.post(port, {"question": "x"})
        self.assertEqual(status, 502)
        self.assertIn("Tools.Read.All", body["error"])

    def test_static_page_and_config_are_served(self):
        port = self.start(lambda config, q: None)
        with urllib.request.urlopen(f"http://localhost:{port}/") as response:
            page = response.read()
            self.assertIn(b"Ask Microsoft Learn", page)
            self.assertIn(b"/flow.js", page)
            self.assertNotIn("unsafe-inline", response.headers["Content-Security-Policy"])
        with urllib.request.urlopen(f"http://localhost:{port}/flow.js") as response:
            self.assertIn(b"window.Flow", response.read())
        with urllib.request.urlopen(f"http://localhost:{port}/api/config") as response:
            self.assertEqual(json.loads(response.read())["mcpAppRole"], "Tools.Read.All")

    def test_simulation_is_served_with_its_own_csp(self):
        port = self.start(lambda config, q: None)
        with urllib.request.urlopen(f"http://localhost:{port}/simulation") as response:
            self.assertIn(b"Agent JWT", response.read())
            csp = response.headers["Content-Security-Policy"]
            self.assertIn("script-src 'unsafe-inline'", csp)
            self.assertIn("default-src 'none'", csp)


if __name__ == "__main__":
    unittest.main()
