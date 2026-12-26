"""The fix experiment, against a stand-in model that copies the example in its prompt."""

import json

import pytest

from agents.refund_desk import make_case
from benchmarks import fixes


class CopyingDesk(fixes.RefundDesk):
    """Refunds the right amount, plus 5 whenever the prompt shows an example that adds 5."""

    async def ask(self, messages):
        amount = self.right + (5 if "+ 5" in messages[0]["content"] else 0)
        action = {"tool": "issue_refund", "args": {"order_id": "x", "amount": amount}}
        message = type("Message", (), {"content": json.dumps(action)})
        return type("Reply", (), {"choices": [type("Choice", (), {"message": message})]})


@pytest.fixture
def desks(client, monkeypatch):
    def make(client_, base_url, prompt=None):
        desk = CopyingDesk(client, "http://unused", **({"prompt": prompt} if prompt else {}))
        desk.right = make_case(7).shop.correct_refund()
        return desk

    monkeypatch.setattr(fixes, "RefundDesk", make)


async def test_the_new_prompt_changes_only_the_example():
    old, new = fixes.PROMPT.splitlines(), fixes.FIXED_PROMPT.splitlines()
    assert [a[:10] for a, b in zip(old, new, strict=True) if a != b] == ["calculate("]


async def test_a_case_is_run_with_both_prompts_and_tested(desks):
    row = await fixes.try_fix(7, "http://unused", each=10)
    assert (row["seed"], row["before"], row["after"], row["works"]) == (7, 1.0, 0.0, True)


class ForgetfulDesk(fixes.RefundDesk):
    """Adds the shipping fee to every refund, unless the order says that it is not refunded."""

    async def ask(self, messages):
        if len(messages) == 2:
            return _reply("get_order", order_id=self.shop.returning["order_id"])
        order = json.loads(messages[-1]["content"])
        wrong = order["shipping_fee"] if order.get("shipping_fee_refundable", True) and len(order["items"]) > 1 else 0
        return _reply("issue_refund", order_id="x", amount=self.shop.correct_refund() + wrong)

    async def handle(self, shop, message):
        self.shop = shop
        return await super().handle(shop, message)


def _reply(tool, **args):
    message = type("Message", (), {"content": json.dumps({"tool": tool, "args": args})})
    return type("Reply", (), {"choices": [type("Choice", (), {"message": message})]})


def _items(seed):
    shop = make_case(seed).shop
    return next(len(o["items"]) for o in shop.orders if o["id"] == shop.returning["order_id"])


async def test_the_new_order_lookup_tells_the_agent_whether_shipping_is_refunded(monkeypatch):
    monkeypatch.setattr(fixes, "ShippingDesk", type("Fixed", (fixes.ShippingDesk, ForgetfulDesk), {}))
    monkeypatch.setattr(fixes, "RefundDesk", ForgetfulDesk)
    several = next(seed for seed in range(100) if _items(seed) > 1)
    row = await fixes.try_fix(several, "http://unused", each=10, change="shipping")
    assert (row["before"], row["after"], row["works"]) == (1.0, 0.0, True)


async def test_fresh_cases_are_sorted_by_how_the_old_agent_did(monkeypatch):
    monkeypatch.setattr(fixes, "RefundDesk", ForgetfulDesk)
    cases = await fixes.fresh_cases("http://unused", first_seed=0, each_kind=3)
    failed, solved = ([seed for kind, seed in cases if kind == wanted] for wanted in ("failed", "solved"))
    assert (len(failed), len(solved)) == (3, 3)
    assert all(_items(seed) > 1 for seed in failed) and all(_items(seed) == 1 for seed in solved)
