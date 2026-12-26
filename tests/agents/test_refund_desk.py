"""The refund desk's own rules, and its loop against a local OpenAI-compatible server."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agents.refund_desk import RefundDesk, Shop, make_case
from fathom_sdk import record_async


def shop(category="kitchen", opened=False, damaged=False, days_ago=10, member=False, everything=True):
    items = [{"sku": "S1", "name": "blender", "category": category, "price": 80.0}]
    if not everything:
        items.append({"sku": "S2", "name": "desk lamp", "category": "home", "price": 30.0})
    return Shop(
        today="2026-06-30",
        customers=[{"id": "C1", "name": "Ana Ruiz", "email": "ana@example.com", "member": member}],
        orders=[{"id": "O1", "customer_id": "C1", "delivered_days_ago": days_ago, "shipping_fee": 5.0, "items": items}],
        policies={
            "kitchen": {"return_window_days": 30, "restocking_fee_percent": 20},
            "home": {"return_window_days": 30, "restocking_fee_percent": 10},
        },
        returning={"order_id": "O1", "sku": "S1", "opened": opened, "damaged": damaged},
    )


@pytest.mark.parametrize(
    "case, amount",
    [
        (shop(), 85.0),  # whole order comes back: price and shipping
        (shop(everything=False), 80.0),  # part of it: price only
        (shop(everything=False, opened=True), 64.0),  # opened: 20% fee
        (shop(everything=False, opened=True, member=True), 80.0),  # members pay no fee
        (shop(everything=False, opened=True, damaged=True), 80.0),  # damaged: no fee
        (shop(days_ago=31), 0.0),  # too late
        (shop(days_ago=31, damaged=True), 85.0),  # damaged goods have 90 days
        (shop(days_ago=91, damaged=True), 0.0),
    ],
)
def test_the_right_refund_follows_from_the_rules(case, amount):
    assert case.correct_refund() == amount


def test_generated_cases_are_repeatable_and_varied():
    assert make_case(7).message == make_case(7).message
    cases = [make_case(seed) for seed in range(200)]
    refused = sum(case.shop.correct_refund() == 0 for case in cases)
    assert 20 <= refused <= 100
    assert len({case.shop.correct_refund() for case in cases}) > 60


@pytest.fixture
def model():
    """A local server that answers like an OpenAI-compatible one, from a fixed list of actions."""
    actions = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            reply = {"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(actions.pop(0))}}],
                     "id": "x", "object": "chat.completion", "created": 0, "model": "local", "usage": {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}}
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield actions, f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


async def test_desk_follows_the_models_actions_and_records_every_step(client, model):
    actions, url = model
    case = make_case(3)
    actions += [
        {"tool": "find_customer", "args": {"email": case.shop.customers[0]["email"]}},
        {"tool": "get_order", "args": {"order_id": "nope"}},
        {"tool": "note", "args": {"question": "in the window?", "answer": "yes, 10 <= 30"}},
        {"tool": "calculate", "args": {"expression": "80 * (1 - 0.2)"}},
        {"tool": "issue_refund", "args": {"order_id": case.shop.returning["order_id"], "amount": 64}},
    ]
    desk = RefundDesk(client, base_url=url)
    recording = await record_async(desk.handle, case.shop, case.message)
    names = [step.name for step in recording.steps]
    assert names == ["decide", "find_customer", "decide", "get_order", "decide", "note", "decide", "calculate", "decide", "issue_refund"]
    assert "no order" in recording.steps[3].output["error"]
    assert recording.steps[7].output == {"result": 64.0}
    assert "returning" not in repr([step.input for step in recording.steps])  # the trace must not hold the answer
    assert recording.result == 64.0
    assert (await recording.certify_async()).exact


async def test_calculator_only_does_arithmetic(client, model):
    actions, url = model
    actions += [
        {"tool": "calculate", "args": {"expression": "__import__('os').getcwd()"}},
        {"tool": "refuse", "args": {"reason": "no"}},
    ]
    recording = await record_async(RefundDesk(client, base_url=url).handle, make_case(1).shop, "hi")
    assert "error" in recording.steps[1].output
    assert recording.result == 0.0
