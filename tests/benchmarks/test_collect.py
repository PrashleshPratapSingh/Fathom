"""A planted mistake must really be one, or the benchmark's labels would be wrong."""

import asyncio
import json
import random

import pytest
from openai.types.chat import ChatCompletion

from agents.refund_desk import make_case
from benchmarks.collect import ScriptedDesk, corrupt, measure, planted_failure, transcript
from fathom_sdk import record_async

SEEDS = range(60)


def action(tool, **args):
    return {"thought": "fine", "tool": tool, "args": args}


def returned(shop):
    order = next(o for o in shop.orders if o["id"] == shop.returning["order_id"])
    return order, next(i for i in order["items"] if i["sku"] == shop.returning["sku"])


@pytest.mark.parametrize("seed", SEEDS)
def test_wrong_answers_contradict_the_rules(seed):
    shop = make_case(seed).shop
    order, item = returned(shop)
    policy, damaged = shop.policies[item["category"]], shop.returning["damaged"]

    def answer(question):
        return corrupt(action("note", question=question, answer="?"), shop, random.Random(0))["args"]["answer"]

    in_time = order["delivered_days_ago"] <= (90 if damaged else policy["return_window_days"])
    assert answer("Is the order within the return window?").startswith("No" if in_time else "Yes")
    assert answer("Is the shipping fee refunded?").startswith("No" if len(order["items"]) == 1 else "Yes")
    fee_due = shop.returning["opened"] and not damaged
    assert answer("Which restocking fee applies?").startswith("No" if fee_due else "The")


@pytest.mark.parametrize("seed", SEEDS)
def test_wrong_actions_differ_from_the_right_ones(seed):
    shop, rng = make_case(seed).shop, random.Random(seed)
    order, item = returned(shop)
    for right in (
        action("get_order", order_id=order["id"]),
        action("get_policy", category=item["category"]),
        action("calculate", expression=f"{item['price']} + {order['shipping_fee']}"),
        action("issue_refund", order_id=order["id"], amount=50.0),
    ):
        wrong = corrupt(right, shop, rng)
        assert wrong["tool"] == right["tool"]
        assert wrong["args"] != right["args"]
    assert corrupt(action("find_customer", email="x"), shop, rng) is None


async def test_the_planted_step_is_the_one_that_was_changed(client):
    case = make_case(4)
    order, item = returned(case.shop)
    right = case.shop.correct_refund()

    def reply(act):
        return ChatCompletion.model_validate({
            "id": "x", "object": "chat.completion", "created": 0, "model": "local",
            "usage": {"prompt_tokens": 1, "completion_tokens": 3, "total_tokens": 4},
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(act)}}],
        })

    class Desk(ScriptedDesk):
        async def ask(self, messages):
            turn = sum(m["role"] == "assistant" for m in messages)
            if turn < len(self.script):
                return self.script[turn]
            if turn == 0:
                return reply(action("calculate", expression=f"{right} * 1.0"))
            return reply(action("issue_refund", order_id=order["id"], amount=json.loads(messages[-1]["content"])["result"]))

    desk = Desk(client, "http://unused")
    good = await record_async(desk.handle, case.shop, case.message)
    assert good.result == right > 0
    bad, planted = await planted_failure(desk, case, good, random.Random(1))
    assert bad.result != right
    changed = [i for i, (a, b) in enumerate(zip(transcript(good).splitlines(), transcript(bad).splitlines())) if a != b]
    assert planted == changed[0]
    assert (await bad.certify_async()).exact

    outcomes = await measure(desk, case, bad, asyncio.Semaphore(10))
    assert not any(failed for failed, _, _ in outcomes[planted])
    assert all(failed for step, runs in outcomes.items() if step > planted for failed, _, _ in runs)
