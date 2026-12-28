import json

import httpx
import pytest

from agent.llm import APIError, Budget, BudgetExceeded, Claude, OutputError

MSG = [{"role": "user", "content": "hi"}]


def events(blocks, stop="end_turn", finish=True, out=10):
    ev = [{"type": "message_start", "message": {"usage": {"input_tokens": 100, "output_tokens": 1}}}, {"type": "ping"}]
    for i, b in enumerate(blocks):
        if isinstance(b, str):
            ev.append({"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}})
            ev += [{"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b[j:j + 7]}}
                   for j in range(0, len(b), 7)]
        else:
            name, args = b
            raw = json.dumps(args)
            ev.append({"type": "content_block_start", "index": i, "content_block":
                       {"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": {}}})
            ev += [{"type": "content_block_delta", "index": i,
                    "delta": {"type": "input_json_delta", "partial_json": raw[j:j + 7]}} for j in range(0, len(raw), 7)]
        ev.append({"type": "content_block_stop", "index": i})
    if finish:
        ev += [{"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": out}},
               {"type": "message_stop"}]
    return ev


def ok(*blocks, **kw):
    return raw(events(blocks, **kw))


def raw(evs):
    return httpx.Response(200, content="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in evs))


def fail(status, headers=None):
    return httpx.Response(status, headers=headers, json={"error": {"type": "x", "message": "y"}})


def client(*responses, budget=1.0, model="claude-sonnet-5-6"):
    queue, sent, slept = list(responses), [], []

    def handler(req):
        sent.append(json.loads(req.content))
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    c = Claude(model, Budget(budget), http=httpx.Client(transport=httpx.MockTransport(handler)), sleep=slept.append)
    c.sent, c.slept = sent, slept
    return c


def test_streams_text_and_counts_cost():
    c, seen = client(ok("hello there, world")), []
    assert c.stream(MSG, on_text=seen.append).text == "hello there, world" == "".join(seen)
    assert len(seen) > 1
    assert c.budget.spent == pytest.approx((100 * 2 + 10 * 10) / 1e6)


def test_joins_tool_input_fragments():
    r = client(ok("ok", ("edit", {"path": "a/b.py", "n": 1}), stop="tool_use")).stream(MSG)
    assert r.content[1]["input"] == {"path": "a/b.py", "n": 1}


def test_obeys_retry_after_then_succeeds():
    c = client(fail(429, {"retry-after": "3"}), fail(529), httpx.ConnectError("down"), ok("yes"))
    assert c.stream(MSG).text == "yes"
    assert c.slept[0] == 3 and len(c.slept) == 3


@pytest.mark.parametrize("r", [fail(400), fail(401), fail(500, {"x-should-retry": "false"}),
                               fail(429, {"retry-after": "3600"})])
def test_does_not_retry(r):
    c = client(r)
    with pytest.raises(APIError):
        c.stream(MSG)
    assert len(c.sent) == 1


def test_gives_up():
    c = client(*[fail(529)] * 5)
    with pytest.raises(APIError):
        c.stream(MSG)
    assert len(c.sent) == 5


@pytest.mark.parametrize("tail", [[], [{"type": "error", "error": {"type": "overloaded_error", "message": "m"}}]])
def test_broken_stream_restarts_and_is_still_billed(tail):
    restarts = []
    c = client(raw(events(["half an answer"], finish=False) + tail), ok("whole"))
    assert c.stream(MSG, on_restart=lambda: restarts.append(1)).text == "whole"
    assert restarts == [1]
    assert c.budget.spent > 2 * 100 * 2 / 1e6 + 10 * 10 / 1e6


def test_budget_blocks_before_sending():
    c = client(ok("x"), budget=0.0001)
    with pytest.raises(BudgetExceeded):
        c.stream(MSG)
    assert c.sent == []


def test_budget_shrinks_max_tokens():
    c = client(ok("x"), budget=0.01)
    c.stream(MSG)
    assert 256 <= c.sent[0]["max_tokens"] < 1000


def test_unknown_model_refused():
    with pytest.raises(ValueError):
        client(model="mystery")


SCHEMA = {"type": "object", "properties": {"n": {"type": "string", "maxLength": 3}}, "required": ["n"],
          "additionalProperties": False}


def test_json_repairs_what_the_api_does_not_enforce():
    c = client(ok('{"n": "toolong"}'), ok('{"n": "ok"}'))
    assert c.json(MSG, SCHEMA) == {"n": "ok"}
    assert c.sent[0]["output_config"]["format"]["schema"] == SCHEMA
    assert "longer than 3" in c.sent[1]["messages"][-1]["content"]


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_json_rejects_unfinished_replies(stop):
    with pytest.raises(OutputError, match=stop):
        client(ok('{"n": "a"}', stop=stop)).json(MSG, SCHEMA)
