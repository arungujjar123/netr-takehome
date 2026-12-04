"""One small LLM adapter module over stdlib urllib (D-30): Gemini, Anthropic, OpenAI behind one
tool-calling interface. No SDKs. Keys come from the environment via part2.shared.config.select_llm.

Request formats and default models were taken from each provider's official docs on 2026-12-05:
- Gemini: generateContent v1beta, `x-goog-api-key`, tools[].functionDeclarations, functionCall /
  functionResponse parts; model content (incl. thoughtSignature) is echoed back unchanged.
  https://aistudio.google.com/docs/function-calling.md?generate-content=true
  https://aistudio.google.com/docs/thought-signatures.md?generate-content=true
  https://aistudio.google.com/docs/models/gemini-3.5-flash-lite
- Anthropic: Messages API, `x-api-key`, `anthropic-version: 2026-10-21` (as in the docs' examples),
  tools[{name, description, input_schema}], tool_use / tool_result blocks.
  https://platform.claude.com/docs/en/agents-and-tools/tool-use/implement-tool-use
  https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls
  https://platform.claude.com/docs/en/about-claude/models/overview
- OpenAI: Responses API (the docs say Chat Completions supports tools on current models only with
  reasoning_effort "none"), tools[{type:"function", name, description, parameters}], function_call /
  function_call_output items.
  https://developers.openai.com/api/docs/guides/function-calling
  https://developers.openai.com/api/docs/models/gpt-6-luna
  https://developers.openai.com/api/docs/guides/migrate-to-responses

Only the question, the tool definitions and op results are sent. Never Part 1 data, never secrets.
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field

DEFAULT_MODELS = {
    "gemini": "gemini-3.5-flash-lite",
    "anthropic": "claude-haiku-5-5",
    "openai": "gpt-6-luna",
}
BASE_URLS = {
    "gemini": "https://generativelanguage.googleapis.com",
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com",
}
ANTHROPIC_VERSION = "2026-10-21"
TIMEOUT_S = 45


class ProviderError(Exception):
    """kind: rate_limited | timeout | network | http | auth | bad_response"""

    def __init__(self, kind, message, status=None, retry_after=None):
        super().__init__(message)
        self.kind, self.status, self.retry_after = kind, status, retry_after


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Turn:
    text: str
    calls: list = field(default_factory=list)


def urllib_transport(url, headers, data: bytes, timeout):
    """-> (status, headers dict lower-cased, body bytes). Raises ProviderError for network failures."""
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read() or b""
    except (socket.timeout, TimeoutError) as e:
        raise ProviderError("timeout", f"timed out after {timeout}s") from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            raise ProviderError("timeout", f"timed out after {timeout}s") from e
        raise ProviderError("network", f"network error: {e.reason}") from e


def _post(transport, url, headers, body, timeout):
    status, rh, raw = transport(url, headers, json.dumps(body).encode("utf-8"), timeout)
    if status == 429:
        ra = rh.get("retry-after")
        try:
            ra = float(ra) if ra is not None else None
        except ValueError:
            ra = None
        raise ProviderError("rate_limited", "provider rate limit (429)", status, ra)
    if status in (401, 403):
        raise ProviderError("auth", f"provider rejected the API key ({status})", status)
    if status >= 400:
        snippet = raw[:300].decode("utf-8", "replace")
        raise ProviderError("http", f"provider HTTP {status}: {snippet}", status)
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError as e:
        raise ProviderError("bad_response", "provider returned non-JSON") from e


class Conversation:
    provider = ""

    def __init__(self, api_key, model, system, tools, transport=None, base_url=None, timeout=TIMEOUT_S):
        self.api_key = api_key
        self.model = model or DEFAULT_MODELS[self.provider]
        self.system, self.tools = system, tools
        self.transport = transport or urllib_transport
        self.base_url = (base_url or BASE_URLS[self.provider]).rstrip("/")
        self.timeout = timeout

    def add_user(self, text):
        raise NotImplementedError

    def step(self) -> Turn:
        raise NotImplementedError

    def add_tool_results(self, results):
        """results: list of (ToolCall, result_json_str, is_error)"""
        raise NotImplementedError


class GeminiConversation(Conversation):
    provider = "gemini"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.contents = []

    def add_user(self, text):
        self.contents.append({"role": "user", "parts": [{"text": text}]})

    def step(self):
        body = {
            "systemInstruction": {"parts": [{"text": self.system}]},
            "contents": self.contents,
            "tools": [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}
                if t["parameters"].get("properties") else {"name": t["name"], "description": t["description"]}
                for t in self.tools]}],
        }
        url = f"{self.base_url}/v1beta/models/{self.model}:generateContent"
        r = _post(self.transport, url, {"Content-Type": "application/json", "x-goog-api-key": self.api_key},
                  body, self.timeout)
        cands = r.get("candidates") or []
        if not cands or not (cands[0].get("content") or {}).get("parts"):
            reason = (r.get("promptFeedback") or {}).get("blockReason") or (cands[0].get("finishReason") if cands else None)
            raise ProviderError("bad_response", f"Gemini returned no content ({reason})")
        content = cands[0]["content"]
        self.contents.append(content)          # echo unchanged: keeps thoughtSignature in its original part
        texts, calls = [], []
        for p in content["parts"]:
            if "functionCall" in p:
                fc = p["functionCall"]
                calls.append(ToolCall(fc.get("id") or "", fc.get("name", ""), fc.get("args") or {}))
            elif "text" in p and not p.get("thought"):
                texts.append(p["text"])
        return Turn("".join(texts).strip(), calls)

    def add_tool_results(self, results):
        parts = []
        for call, result, _err in results:
            fr = {"name": call.name, "response": {"result": json.loads(result)}}
            if call.id:
                fr["id"] = call.id
            parts.append({"functionResponse": fr})
        self.contents.append({"role": "user", "parts": parts})


class AnthropicConversation(Conversation):
    provider = "anthropic"
    max_tokens = 1500

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.messages = []

    def add_user(self, text):
        self.messages.append({"role": "user", "content": text})

    def step(self):
        body = {"model": self.model, "max_tokens": self.max_tokens, "system": self.system,
                "messages": self.messages,
                "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                          for t in self.tools]}
        r = _post(self.transport, f"{self.base_url}/v1/messages",
                  {"Content-Type": "application/json", "x-api-key": self.api_key,
                   "anthropic-version": ANTHROPIC_VERSION}, body, self.timeout)
        content = r.get("content")
        if not isinstance(content, list):
            raise ProviderError("bad_response", "Anthropic response has no content list")
        self.messages.append({"role": "assistant", "content": content})
        texts = [b.get("text", "") for b in content if b.get("type") == "text"]
        calls = [ToolCall(b["id"], b["name"], b.get("input") or {}) for b in content if b.get("type") == "tool_use"]
        return Turn("".join(texts).strip(), calls)

    def add_tool_results(self, results):
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": result, **({"is_error": True} if err else {})}
            for call, result, err in results]})


class OpenAIConversation(Conversation):
    provider = "openai"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.input = []

    def add_user(self, text):
        self.input.append({"role": "user", "content": text})

    def step(self):
        body = {"model": self.model, "instructions": self.system, "input": self.input,
                "tools": [{"type": "function", "name": t["name"], "description": t["description"],
                           "parameters": t["parameters"]} for t in self.tools]}
        r = _post(self.transport, f"{self.base_url}/v1/responses",
                  {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
                  body, self.timeout)
        output = r.get("output")
        if not isinstance(output, list):
            raise ProviderError("bad_response", "OpenAI response has no output list")
        self.input.extend(output)              # echo items (function_call, reasoning, message) for the next turn
        texts, calls = [], []
        for item in output:
            if item.get("type") == "function_call":
                try:
                    args = json.loads(item.get("arguments") or "{}")
                except ValueError:
                    args = {}
                calls.append(ToolCall(item.get("call_id") or str(uuid.uuid4()), item.get("name", ""), args))
            elif item.get("type") == "message":
                for c in item.get("content") or []:
                    if c.get("type") == "output_text":
                        texts.append(c.get("text", ""))
        return Turn("".join(texts).strip(), calls)

    def add_tool_results(self, results):
        for call, result, _err in results:
            self.input.append({"type": "function_call_output", "call_id": call.id, "output": result})


CONVERSATIONS = {"gemini": GeminiConversation, "anthropic": AnthropicConversation, "openai": OpenAIConversation}


def make_conversation(llm_settings, system, tools, transport=None, base_url=None, timeout=TIMEOUT_S):
    cls = CONVERSATIONS[llm_settings.provider]
    return cls(llm_settings.api_key, llm_settings.model, system, tools, transport=transport, base_url=base_url,
               timeout=timeout)
