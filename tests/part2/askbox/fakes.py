"""Scripted provider transports for mocked-API tests. No network."""
import json


class ScriptedTransport:
    """Returns queued (status, headers, body_obj) responses and records every request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, url, headers, data, timeout):
        self.requests.append({"url": url, "headers": dict(headers), "body": json.loads(data.decode("utf-8"))})
        if not self.responses:
            raise AssertionError("unexpected extra provider request")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        status, headers, body = r
        return status, headers, json.dumps(body).encode("utf-8") if not isinstance(body, bytes) else body


# --- response builders in each provider's documented shape ---------------------------------------
def gemini_call(name, args, call_id="fc-1", signature="sig-abc"):
    part = {"functionCall": {"name": name, "args": args, "id": call_id}}
    if signature:
        part["thoughtSignature"] = signature
    return 200, {}, {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}]}


def gemini_text(text):
    return 200, {}, {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}]}


def anthropic_call(name, args, call_id="toolu_01"):
    return 200, {}, {"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "stop_reason": "tool_use",
                     "content": [{"type": "text", "text": "Let me check."},
                                 {"type": "tool_use", "id": call_id, "name": name, "input": args}]}


def anthropic_text(text):
    return 200, {}, {"id": "msg_2", "type": "message", "role": "assistant", "model": "m", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": text}]}


def openai_call(name, args, call_id="call_1"):
    return 200, {}, {"id": "resp_1", "output": [
        {"id": "rs_1", "type": "reasoning", "summary": []},
        {"id": "fc_1", "type": "function_call", "call_id": call_id, "name": name, "arguments": json.dumps(args)}]}


def openai_text(text):
    return 200, {}, {"id": "resp_2", "output": [
        {"id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
         "content": [{"type": "output_text", "annotations": [], "text": text}]}]}


def rate_limited(retry_after="30"):
    return 429, {"retry-after": retry_after}, {"error": {"type": "rate_limit_error", "message": "slow down"}}
