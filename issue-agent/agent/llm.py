"""Claude Messages API over plain HTTP: streaming, retries, cost cap, JSON output."""
import json
import os
import random
import time
from dataclasses import dataclass, field

import httpx

from .schema import check

URL = "https://api.anthropic.com/v1/messages"
# USD per million tokens: input, output, 5-minute cache write, cache read.
# From platform.claude.com/docs/en/about-claude/pricing, checked 2026-12-28.
PRICES = {
    "claude-opus-5-6": (4, 20, 5, 0.20),
    "claude-sonnet-5-6": (2, 10, 2.5, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
HAIKU_LONG = (0.50, 2.50, 0.625, 0.05)  # Haiku prompts over 100k tokens
RETRY_STATUS = {408, 409, 429}
RETRY_STREAM_ERRORS = {"overloaded_error", "api_error", "timeout_error", "rate_limit_error"}


class APIError(Exception):
    def __init__(self, message, retryable=False, retry_after=None):
        super().__init__(message)
        self.retryable, self.retry_after = retryable, retry_after


class BudgetExceeded(Exception):
    pass


class OutputError(Exception):
    """The response finished, but isn't usable output (refusal, cut off, bad JSON)."""


def prices(model, prompt_tokens):
    if model not in PRICES:
        raise ValueError(f"No price for {model}. Add it to PRICES so the cap works.")
    if model == "claude-haiku-5-5" and prompt_tokens > 100_000:
        return HAIKU_LONG
    return PRICES[model]


def cost(model, usage):
    n = [usage.get(k) or 0 for k in (
        "input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
    return sum(a * b for a, b in zip(n, prices(model, n[0] + n[2] + n[3]))) / 1e6


@dataclass
class Budget:
    limit: float
    spent: float = 0.0

    def fit(self, model, body):
        """Return the largest max_tokens the remaining money can pay for.

        Input is estimated at 3 bytes a token, so this is a guard, not an exact bill.
        """
        est = len(json.dumps(body, ensure_ascii=False).encode()) // 3
        p = prices(model, est)
        left = self.limit - self.spent - est * max(p[0], p[2]) / 1e6
        tokens = min(body["max_tokens"], int(left / p[1] * 1e6))
        if tokens < 256:
            raise BudgetExceeded(f"${self.spent:.4f} of ${self.limit:.2f} spent; next call may not fit")
        return tokens


@dataclass
class Reply:
    content: list = field(default_factory=list)
    stop_reason: str | None = None
    usage: dict = field(default_factory=dict)
    done: bool = False

    @property
    def text(self):
        return "".join(b["text"] for b in self.content if b["type"] == "text")


class Claude:
    def __init__(self, model="claude-sonnet-5-6", budget=None, max_retries=4,
                 http=None, sleep=time.sleep):
        prices(model, 0)  # fail now rather than after spending money
        self.model, self.budget = model, budget or Budget(0.50)
        self.max_retries, self.sleep = max_retries, sleep
        self.http = http or httpx.Client(timeout=httpx.Timeout(120, connect=10))

    def stream(self, messages, *, on_text=None, on_restart=None, max_tokens=8000, **params):
        """Send one request. Returns only a complete Reply, never a partial one.

        If a stream dies halfway it starts again from the top, and on_restart()
        tells the caller to discard the text it has already shown.
        """
        body = {"model": self.model, "max_tokens": max_tokens, "messages": messages,
                "stream": True, **params}
        for attempt in range(self.max_retries + 1):
            body["max_tokens"] = self.budget.fit(self.model, {**body, "max_tokens": max_tokens})
            reply = Reply()
            try:
                self._attempt(body, reply, on_text)
                return reply
            except APIError as e:
                if not e.retryable or attempt == self.max_retries:
                    raise
                wait = e.retry_after
                if wait is None:
                    wait = min(8, 0.5 * 2 ** attempt) * random.uniform(0.5, 1)
                if wait > 60:
                    raise
                if reply.content and on_restart:
                    on_restart()
                self.sleep(wait)
            finally:
                self._charge(reply)

    def json(self, messages, schema, *, repairs=1, **kw):
        """Return data matching schema.

        The API enforces the shape. We check again because it doesn't enforce every
        keyword (some string lengths, for example), and ask for a repair if needed.
        """
        messages = list(messages)
        for left in range(repairs, -1, -1):
            reply = self.stream(messages, output_config=json_format(schema), **kw)
            try:
                return parse_json(reply, schema)
            except json.JSONDecodeError as e:
                problem = str(e)
            except SchemaMismatch as e:
                problem = str(e)
            if not left:
                raise OutputError(problem)
            messages += [{"role": "assistant", "content": reply.content},
                         {"role": "user", "content": f"That broke these rules: {problem}. Send corrected JSON."}]

    def _attempt(self, body, reply, on_text):
        headers = {"x-api-key": os.environ.get("ANTHROPIC_API_KEY", ""),
                   "anthropic-version": "2026-10-21"}
        try:
            with self.http.stream("POST", URL, json=body, headers=headers) as r:
                if r.status_code >= 400:
                    r.read()
                    raise http_error(r)
                for event in sse(r.iter_lines()):
                    apply_event(reply, event, on_text)
        except httpx.TransportError as e:
            raise APIError(f"connection failed: {e!r}", retryable=True) from e
        if not reply.done:
            raise APIError("stream closed before message_stop", retryable=True)

    def _charge(self, reply):
        usage = dict(reply.usage)
        if usage and not reply.done:
            # A dropped stream never reports its final count, so estimate what arrived.
            seen = len(json.dumps(reply.content, ensure_ascii=False).encode()) // 3
            usage["output_tokens"] = max(usage.get("output_tokens") or 0, seen)
        self.budget.spent += cost(self.model, usage)


class SchemaMismatch(Exception):
    pass


def json_format(schema):
    return {"format": {"type": "json_schema", "schema": schema}}


def parse_json(reply, schema):
    if reply.stop_reason != "end_turn":  # refusal, max_tokens, ... may leave broken JSON
        raise OutputError(f"no usable JSON: stop_reason is {reply.stop_reason}")
    data = json.loads(reply.text)
    if errors := check(data, schema):
        raise SchemaMismatch("; ".join(errors))
    return data


def http_error(r):
    try:
        err = r.json()["error"]
        message = f"{r.status_code} {err['type']}: {err['message']}"
    except (ValueError, KeyError, TypeError):
        message = f"{r.status_code}: {r.text[:200]}"
    retryable = r.status_code in RETRY_STATUS or r.status_code >= 500
    if (hint := r.headers.get("x-should-retry")) in ("true", "false"):
        retryable = hint == "true"
    try:
        after = max(0.0, float(r.headers["retry-after"]))
    except (KeyError, ValueError):
        after = None
    return APIError(message, retryable, after)


def sse(lines):
    data = []
    for line in lines:
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            yield json.loads("\n".join(data))
            data = []


def apply_event(reply, e, on_text=None):
    kind = e["type"]
    if kind == "message_start":
        reply.usage.update(e["message"]["usage"])
    elif kind == "content_block_start":
        block = dict(e["content_block"])
        if block["type"] == "tool_use":
            block["input"] = ""  # JSON fragments collect here until the block stops
        reply.content.append(block)
    elif kind == "content_block_delta":
        block, d = reply.content[e["index"]], e["delta"]
        if d["type"] == "text_delta":
            block["text"] += d["text"]
            if on_text:
                on_text(d["text"])
        elif d["type"] == "input_json_delta":
            block["input"] += d["partial_json"]
        elif d["type"] == "thinking_delta":
            block["thinking"] += d["thinking"]
        elif d["type"] == "signature_delta":
            block["signature"] = d["signature"]
    elif kind == "content_block_stop":
        block = reply.content[e["index"]]
        if block["type"] == "tool_use":
            try:
                block["input"] = json.loads(block["input"] or "{}")
            except json.JSONDecodeError:
                block["input"] = None  # cut off by max_tokens; the agent never runs these
    elif kind == "message_delta":
        reply.stop_reason = e["delta"].get("stop_reason") or reply.stop_reason
        reply.usage.update({k: v for k, v in (e.get("usage") or {}).items() if v is not None})
    elif kind == "message_stop":
        reply.done = True
    elif kind == "error":
        err = e["error"]
        raise APIError(f"mid-stream {err['type']}: {err['message']}", err["type"] in RETRY_STREAM_ERRORS)
    # ping and unknown event types are ignored on purpose
