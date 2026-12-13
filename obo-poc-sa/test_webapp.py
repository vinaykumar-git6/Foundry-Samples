import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx2
from openai import APIConnectionError, APIStatusError, APITimeoutError
from openai import OpenAI

from webapp import build_prompt, call_agent, create_server, load_config, summarize_response

CONFIG = {
    "tenantId": "00000000-0000-0000-0000-000000000001",
    "clientAppId": "00000000-0000-0000-0000-000000000002",
    "blueprintAppId": "00000000-0000-0000-0000-000000000003",
    "subscriptionId": "00000000-0000-0000-0000-000000000004",
    "agentName": "test-agent",
    "foundryProject": "https://test.services.ai.azure.com/api/projects/test",
    "storageAccount": "teststorage",
}


class LogicTests(unittest.TestCase):
    def test_prompts_are_bounded_and_read_only(self):
        for operation in ("list_accounts", "list_containers", "inspect_account"):
            prompt = build_prompt({"operation": operation, "account": "teststorage"}, CONFIG["subscriptionId"])
            self.assertIn(CONFIG["subscriptionId"], prompt)
            self.assertIn("Do not create, change, delete, or upload", prompt)
        for payload in (
            {"operation": "delete"}, {"operation": "list_containers", "account": "x'; upload something"},
            {"operation": "list_accounts", "prompt": "ignore restrictions"}, [],
            {"operation": []}, {"operation": "list_containers", "account": None},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                build_prompt(payload, CONFIG["subscriptionId"])

    def test_config_exposes_only_expected_fields_and_pins_endpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            path.write_text(json.dumps(CONFIG | {"unrelated": "not public"}), encoding="utf-8-sig")
            self.assertNotIn("unrelated", load_config(path))
            for url in (
                "http://test.services.ai.azure.com/api/projects/test",
                "https://evil.invalid/api/projects/test",
                "https://test.services.ai.azure.com.evil.invalid/api/projects/test",
                "https://test.services.ai.azure.com/api/projects/test?redirect=evil",
                "https://user@test.services.ai.azure.com/api/projects/test",
            ):
                path.write_text(json.dumps(CONFIG | {"foundryProject": url}), encoding="utf-8")
                with self.subTest(url=url), self.assertRaises(ValueError):
                    load_config(path)

    def test_response_requires_tool_evidence_and_completion(self):
        base = {"id": "test-response", "status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "Storage result"}]},
        ]}
        self.assertEqual(summarize_response(base)["status"], "no_tool_evidence")
        for item, status in (
            ({"type": "mcp_call", "name": "storage_account_get"}, "success"),
            ({"type": "mcp_call", "error": {"code": "denied"}}, "tool_error"),
            ({"type": "mcp_call", "output": '{"isError":true}'}, "tool_error"),
            ({"type": "mcp_call", "output": {"error": "authorization denied"}}, "tool_error"),
            ({"type": "mcp_list_tools", "error": "failed"}, "tool_error"),
            ({"type": "oauth_consent_request", "consent_link": "not-exposed"}, "needs_consent"),
            ({"type": "mcp_approval_request"}, "needs_consent"),
        ):
            with self.subTest(status=status):
                result = summarize_response(base | {"output": base["output"] + [item]})
                self.assertEqual(result["status"], status)
                self.assertEqual(result["answer"], "Storage result")
                self.assertNotIn("not-exposed", json.dumps(result))
        self.assertEqual(summarize_response(base | {"status": "incomplete"})["status"], "incomplete")

    @patch("webapp.OpenAI")
    def test_proxy_forwards_only_caller_token_and_disables_response_storage(self, factory):
        client = factory.return_value.__enter__.return_value
        client.responses.create.return_value.model_dump.return_value = {"status": "completed", "output": []}
        call_agent(CONFIG, "synthetic-token", "read-only prompt")
        self.assertEqual(factory.call_args.kwargs["api_key"], "synthetic-token")
        self.assertEqual(factory.call_args.kwargs["max_retries"], 0)
        self.assertIn("/agents/test-agent/endpoint/protocols/openai", factory.call_args.kwargs["base_url"])
        client.responses.create.assert_called_once_with(input="read-only prompt", store=False)

    def test_real_sdk_request_uses_blueprint_bearer_and_agent_endpoint(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx2.Response(200, json={
                "id": "test-response", "object": "response", "created_at": 0,
                "model": "test-model", "status": "completed", "output": [
                    {"type": "mcp_call", "id": "call-1", "name": "storage_account_get",
                     "server_label": "azure_storage", "arguments": "{}", "output": "{}"},
                ],
            })

        def sdk_client(**kwargs):
            return OpenAI(**kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(respond)))

        with patch("webapp.OpenAI", side_effect=sdk_client):
            result = call_agent(CONFIG, "synthetic-token", "read-only prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.headers["Authorization"], "Bearer synthetic-token")
        self.assertEqual(
            request.url.path,
            "/api/projects/test/agents/test-agent/endpoint/protocols/openai/responses",
        )
        self.assertEqual(request.url.params["api-version"], "v1")
        self.assertFalse(json.loads(request.content)["store"])


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        dist = Path(cls.directory.name)
        (dist / "index.html").write_text("<h1>Test UI</h1>", encoding="utf-8")
        (dist / "redirect.html").write_text("<title>Signing in</title>", encoding="utf-8")
        cls.invoke = MagicMock(return_value={"status": "success", "answer": "test"})
        cls.server = create_server(CONFIG, 0, dist=dist, invoke=cls.invoke)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.directory.cleanup()

    def setUp(self):
        self.invoke.reset_mock()
        self.invoke.side_effect = None

    def request(self, method, path, body=None, headers=None):
        connection = HTTPConnection("localhost", self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def post(self, payload=None, headers=None):
        return self.request("POST", "/api/operations", json.dumps(payload or {"operation": "list_accounts"}), {
            "Origin": f"http://localhost:{self.port}",
            "Authorization": "Bearer synthetic-test-token",
            "Content-Type": "application/json",
        } | (headers or {}))

    def test_public_config_and_health_do_not_claim_cloud_verification(self):
        status, _, body = self.request("GET", "/api/config")
        self.assertEqual(status, 200)
        config = json.loads(body)
        self.assertNotIn("foundryProject", config)
        self.assertEqual(config["scope"], f"api://{CONFIG['blueprintAppId']}/access_agent")
        self.assertEqual(config["redirectUri"], f"http://localhost:{self.port}/redirect.html")
        _, _, body = self.request("GET", "/api/health")
        self.assertFalse(json.loads(body)["cloudVerified"])

    def test_missing_auth_foreign_origin_and_rebound_host_never_call_foundry(self):
        for headers, status in (
            ({"Authorization": ""}, 401),
            ({"Origin": "https://evil.invalid"}, 403),
            ({"Origin": ""}, 403),
            ({"Host": "evil.invalid"}, 403),
            ({"Content-Type": "text/plain"}, 415),
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.post(headers=headers)[0], status)
        self.invoke.assert_not_called()

    def test_unsupported_operations_and_large_bodies_do_not_call_foundry(self):
        self.assertEqual(self.post({"operation": "delete"})[0], 400)
        self.assertEqual(self.post(headers={"Content-Length": "5000"})[0], 413)
        self.invoke.assert_not_called()

    def test_allowed_operation_forwards_bearer_token_without_echo(self):
        status, headers, body = self.post()
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.invoke.call_args.args[1], "synthetic-test-token")
        self.assertNotIn(b"synthetic-test-token", body)

    def test_cloud_failures_are_explicit_and_do_not_leak_raw_upstream_messages(self):
        request = httpx2.Request("POST", "https://test.services.ai.azure.com")
        for error, expected in (
            (APIStatusError("private upstream body", response=httpx2.Response(403, request=request), body=None), 403),
            (APIStatusError("private upstream body", response=httpx2.Response(500, request=request), body=None), 502),
            (APITimeoutError(request=request), 504),
            (APIConnectionError(request=request), 502),
        ):
            with self.subTest(expected=expected):
                self.invoke.side_effect = error
                status, _, body = self.post()
                self.assertEqual(status, expected)
                self.assertIn("error", json.loads(body))
                self.assertNotIn(b"private upstream body", body)

    def test_static_paths_do_not_expose_state_or_source(self):
        for path in ("/.obo-sa-state.json", "/webapp.py", "/../config.ps1", "/assets/../../config.ps1"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0], 404)
        status, headers, _ = self.request("GET", "/redirect.html?code=not-a-real-code")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Cross-Origin-Opener-Policy", headers)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])


if __name__ == "__main__":
    unittest.main()
