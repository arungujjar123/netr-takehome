"""C-03/C-06: provider adapters against mocked API responses, and provider selection (D-30).

Shapes follow the official docs (URLs in part2/askbox/providers.py). Only Gemini is tested live, by hand,
with the output in the handoff; these tests never touch the network except a local fake server.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from part2.askbox import providers as P
from part2.shared.config import LLMSettings, select_llm
from tests.part2.askbox import fakes as F

TOOLS = [{"name": "visibility", "description": "d", "parameters": {
    "type": "object", "properties": {"start": {"type": "string"}}, "required": ["start"]}},
    {"name": "list_scope", "description": "s", "parameters": {"type": "object", "properties": {}, "required": []}}]


def settings(provider, key="test-key-123", model=None):
    return LLMSettings(provider, key, model, "test")


class SelectionTest(unittest.TestCase):
    def test_order_and_overrides(self):
        self.assertEqual(select_llm({}).provider, "fallback")
        all3 = {"GEMINI_API_KEY": "g", "ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o"}
        self.assertEqual(select_llm(all3).provider, "gemini")
        self.assertEqual(select_llm({"ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o"}).provider, "anthropic")
        self.assertEqual(select_llm({"OPENAI_API_KEY": "o"}).provider, "openai")
        self.assertEqual(select_llm({**all3, "NETR_LLM_PROVIDER": "openai"}).provider, "openai")
        self.assertEqual(select_llm({**all3, "NETR_LLM_PROVIDER": "fallback"}).provider, "fallback")
        self.assertEqual(select_llm({"NETR_LLM_PROVIDER": "anthropic"}).provider, "fallback")

    def test_conversation_class_and_default_models(self):
        for prov, cls in (("gemini", P.GeminiConversation), ("anthropic", P.AnthropicConversation),
                          ("openai", P.OpenAIConversation)):
            c = P.make_conversation(settings(prov), "sys", TOOLS, transport=F.ScriptedTransport([]))
            self.assertIsInstance(c, cls)
            self.assertEqual(c.model, P.DEFAULT_MODELS[prov])
        c = P.make_conversation(settings("gemini", model="my-model"), "sys", TOOLS, transport=F.ScriptedTransport([]))
        self.assertEqual(c.model, "my-model")


class GeminiTest(unittest.TestCase):
    def test_tool_round_trip_echoes_signature(self):
        t = F.ScriptedTransport([F.gemini_call("visibility", {"start": "2026-11-14"}), F.gemini_text("Done 35.1%.")])
        c = P.make_conversation(settings("gemini"), "SYSTEM", TOOLS, transport=t)
        c.add_user("how did we do?")
        turn = c.step()
        self.assertEqual([(x.id, x.name, x.args) for x in turn.calls], [("fc-1", "visibility", {"start": "2026-11-14"})])
        c.add_tool_results([(turn.calls[0], json.dumps({"value": 1}), False)])
        turn2 = c.step()
        self.assertEqual(turn2.text, "Done 35.1%.")
        r0, r1 = t.requests
        self.assertTrue(r0["url"].endswith("/v1beta/models/gemini-3.5-flash-lite:generateContent"))
        self.assertEqual(r0["headers"]["x-goog-api-key"], "test-key-123")
        self.assertEqual(r0["body"]["systemInstruction"], {"parts": [{"text": "SYSTEM"}]})
        decls = r0["body"]["tools"][0]["functionDeclarations"]
        self.assertEqual(decls[0]["parameters"]["required"], ["start"])
        self.assertNotIn("parameters", decls[1])         # no-arg tool: no empty schema
        model_turn, fn_turn = r1["body"]["contents"][1], r1["body"]["contents"][2]
        self.assertEqual(model_turn["parts"][0]["thoughtSignature"], "sig-abc")   # echoed unchanged
        self.assertEqual(fn_turn["role"], "user")
        self.assertEqual(fn_turn["parts"][0]["functionResponse"],
                         {"name": "visibility", "response": {"result": {"value": 1}}, "id": "fc-1"})

    def test_blocked_or_empty_is_bad_response(self):
        t = F.ScriptedTransport([(200, {}, {"promptFeedback": {"blockReason": "SAFETY"}})])
        c = P.make_conversation(settings("gemini"), "s", TOOLS, transport=t)
        c.add_user("q")
        with self.assertRaises(P.ProviderError) as cm:
            c.step()
        self.assertEqual(cm.exception.kind, "bad_response")


class AnthropicTest(unittest.TestCase):
    def test_tool_round_trip(self):
        t = F.ScriptedTransport([F.anthropic_call("visibility", {"start": "2026-11-14"}), F.anthropic_text("ok")])
        c = P.make_conversation(settings("anthropic"), "SYSTEM", TOOLS, transport=t)
        c.add_user("q")
        turn = c.step()
        self.assertEqual(turn.calls[0].id, "toolu_01")
        c.add_tool_results([(turn.calls[0], '{"x":1}', True)])
        self.assertEqual(c.step().text, "ok")
        r0, r1 = t.requests
        self.assertTrue(r0["url"].endswith("/v1/messages"))
        self.assertEqual(r0["headers"]["x-api-key"], "test-key-123")
        self.assertEqual(r0["headers"]["anthropic-version"], P.ANTHROPIC_VERSION)
        self.assertEqual(r0["body"]["model"], "claude-haiku-5-5")
        self.assertEqual(r0["body"]["system"], "SYSTEM")
        self.assertIn("input_schema", r0["body"]["tools"][0])
        self.assertEqual(r1["body"]["messages"][1]["role"], "assistant")
        self.assertEqual(r1["body"]["messages"][2]["content"][0],
                         {"type": "tool_result", "tool_use_id": "toolu_01", "content": '{"x":1}', "is_error": True})

    def test_errors_classified(self):
        for resp, kind in ((F.rate_limited("7"), "rate_limited"), ((401, {}, {"error": {}}), "auth"),
                           ((529, {}, {"type": "error", "error": {"type": "overloaded_error"}}), "http"),
                           ((200, {}, b"<html>"), "bad_response")):
            c = P.make_conversation(settings("anthropic"), "s", TOOLS, transport=F.ScriptedTransport([resp]))
            c.add_user("q")
            with self.assertRaises(P.ProviderError) as cm:
                c.step()
            self.assertEqual(cm.exception.kind, kind)
            if kind == "rate_limited":
                self.assertEqual(cm.exception.retry_after, 7.0)


class OpenAITest(unittest.TestCase):
    def test_responses_round_trip(self):
        t = F.ScriptedTransport([F.openai_call("visibility", {"start": "2026-11-14"}), F.openai_text("fine")])
        c = P.make_conversation(settings("openai"), "SYSTEM", TOOLS, transport=t)
        c.add_user("q")
        turn = c.step()
        self.assertEqual((turn.calls[0].id, turn.calls[0].args), ("call_1", {"start": "2026-11-14"}))
        c.add_tool_results([(turn.calls[0], '{"v":2}', False)])
        self.assertEqual(c.step().text, "fine")
        r0, r1 = t.requests
        self.assertTrue(r0["url"].endswith("/v1/responses"))
        self.assertEqual(r0["headers"]["Authorization"], "Bearer test-key-123")
        self.assertEqual(r0["body"]["instructions"], "SYSTEM")
        self.assertEqual(r0["body"]["tools"][0]["type"], "function")
        self.assertEqual(r0["body"]["tools"][0]["name"], "visibility")
        types = [i.get("type") for i in r1["body"]["input"]]
        self.assertEqual(types, [None, "reasoning", "function_call", "function_call_output"])
        self.assertEqual(r1["body"]["input"][-1], {"type": "function_call_output", "call_id": "call_1",
                                                   "output": '{"v":2}'})


class _FakeAnthropic(BaseHTTPRequestHandler):
    script = []
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, dict(self.headers), body))
        status, headers, payload = type(self).script.pop(0)
        data = json.dumps(payload).encode()
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class LocalFakeServerTest(unittest.TestCase):
    """Exercises the real urllib transport (headers, HTTPError path, Retry-After) against a local server."""

    def test_urllib_transport_against_local_server(self):
        _FakeAnthropic.script = [F.rate_limited("2"), F.anthropic_text("hello")]
        _FakeAnthropic.seen = []
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeAnthropic)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            c = P.make_conversation(settings("anthropic"), "s", TOOLS, base_url=base, timeout=5)
            c.add_user("q")
            with self.assertRaises(P.ProviderError) as cm:
                c.step()
            self.assertEqual((cm.exception.kind, cm.exception.retry_after), ("rate_limited", 2.0))
            c.messages.pop()  # nothing was appended on error; keep the user turn only
            c.add_user("q")
            self.assertEqual(c.step().text, "hello")
            path, headers, _ = _FakeAnthropic.seen[-1]
            self.assertEqual(path, "/v1/messages")
            lower = {k.lower(): v for k, v in headers.items()}
            self.assertEqual(lower["x-api-key"], "test-key-123")
            self.assertEqual(lower["anthropic-version"], P.ANTHROPIC_VERSION)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_connection_refused_is_network_error(self):
        c = P.make_conversation(settings("openai"), "s", TOOLS, base_url="http://127.0.0.1:9", timeout=2)
        c.add_user("q")
        with self.assertRaises(P.ProviderError) as cm:
            c.step()
        self.assertIn(cm.exception.kind, ("network", "timeout"))


if __name__ == "__main__":
    unittest.main()
