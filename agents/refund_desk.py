"""A customer-service agent on a real LLM: reads a message, looks things up, refunds or refuses.

The model picks every action itself. The correct refund follows from the shop's rules in
code, so whether a run succeeded is a fact and not an opinion.

Works with any OpenAI-compatible server, for example a local llama.cpp:

    llama-server -m Qwen3-4B-Q4_K_M.gguf --port 8080
    python -m agents.refund_desk --base-url http://127.0.0.1:8080/v1 --case 3
"""

import argparse
import ast
import asyncio
import json
import operator
import os
import random
from dataclasses import dataclass

from openai import AsyncOpenAI

from fathom_sdk import FathomClient, fathom_trace, find_cause_async, record_async

MAX_TURNS = 14
DAMAGED_WINDOW_DAYS = 90
RULES = [
    "Refund the price of the returned item only.",
    "Refuse if the order was delivered more days ago than the return window.",
    f"Damaged on arrival: the window is {DAMAGED_WINDOW_DAYS} days and there is no restocking fee.",
    "Opened but not damaged: subtract the restocking fee, a percentage of the price. Members never pay it.",
    "Add the shipping fee only if the returned item was the only item in the order.",
]
TOOLS = {
    "find_customer": {"email": "string"},
    "list_orders": {"customer_id": "string"},
    "get_order": {"order_id": "string"},
    "get_policy": {"category": "string"},
    "note": {"question": "string", "answer": "string"},
    "calculate": {"expression": "string"},
    "issue_refund": {"order_id": "string", "amount": "number"},
    "refuse": {"reason": "string"},
}
PROMPT = """You handle refund requests for a shop. Each turn, call exactly one tool.

find_customer(email): the customer's id and whether they are a member
list_orders(customer_id): their orders, with month and item names
get_order(order_id): delivery, shipping fee and the price and category of each item
get_policy(category): return window, restocking fee and the refund rules
note(question, answer): settle one question in writing
calculate(expression): arithmetic, for example "80 * (1 - 0.2) + 5"
issue_refund(order_id, amount): pay the refund and close the case
refuse(reason): refuse the refund and close the case

First look up the customer, the right order and the policy of the item's category.
Then settle these questions with note, one per turn, comparing the actual numbers:
1. Is the order within the window that applies? If not, refuse.
2. Which restocking fee applies, if any?
3. Is the shipping fee refunded?
Then calculate the amount and issue the refund. Follow the rules exactly.
Answer with JSON on one line: {"thought": "one short sentence", "tool": "...", "args": {...}}"""

ACTION_SCHEMA = {
    "oneOf": [
        {
            "type": "object",
            "properties": {
                "thought": {"type": "string", "maxLength": 240},
                "tool": {"const": tool},
                "args": {
                    "type": "object",
                    "properties": {name: {"type": kind} for name, kind in args.items()},
                    "required": list(args),
                    "additionalProperties": False,
                },
            },
            "required": ["thought", "tool", "args"],
            "additionalProperties": False,
        }
        for tool, args in TOOLS.items()
    ]
}


@dataclass(frozen=True)
class Shop:
    """The shop's records, and what the customer wants to return."""

    today: str
    customers: list[dict]
    orders: list[dict]
    policies: dict[str, dict]
    returning: dict  # order_id, sku, opened, damaged

    def correct_refund(self) -> float:
        order = _find(self.orders, "id", self.returning["order_id"])
        item = _find(order["items"], "sku", self.returning["sku"])
        member = _find(self.customers, "id", order["customer_id"])["member"]
        policy = self.policies[item["category"]]
        damaged = self.returning["damaged"]
        if order["delivered_days_ago"] > (DAMAGED_WINDOW_DAYS if damaged else policy["return_window_days"]):
            return 0.0
        fee = policy["restocking_fee_percent"] if self.returning["opened"] and not damaged and not member else 0
        shipping = order["shipping_fee"] if len(order["items"]) == 1 else 0
        return round(item["price"] * (1 - fee / 100) + shipping, 2)


@dataclass(frozen=True)
class Case:
    shop: Shop
    message: str


class RefundDesk:
    """The agent. `handle` returns the amount refunded, 0.0 if refused, None if it never decided."""

    def __init__(self, client: FathomClient, base_url: str, model: str = "local", temperature: float = 0.7, prompt: str = PROMPT):
        self.llm = AsyncOpenAI(base_url=base_url, api_key=os.environ.get("OPENAI_API_KEY", "not-needed"))
        self.model = model
        self.temperature = temperature
        self.prompt = prompt

        @fathom_trace(client=client, kind="llm_call", model=model)
        async def decide(messages: list[dict]):
            return await self.ask(messages)

        self.client = client
        self.decide = decide

    def tools(self, shop: Shop) -> dict:
        """The tools the model may call, working on this shop's records."""
        client = self.client

        @fathom_trace(client=client, kind="retrieval")
        def find_customer(email):
            found = _find(shop.customers, "email", email.strip().lower())
            return found or {"error": f"no customer with email {email}"}

        @fathom_trace(client=client, kind="retrieval")
        def list_orders(customer_id):
            orders = [o for o in shop.orders if o["customer_id"] == customer_id]
            return {"orders": [{"id": o["id"], "month": o["month"], "items": [i["name"] for i in o["items"]]} for o in orders]}

        @fathom_trace(client=client, kind="retrieval")
        def get_order(order_id):
            return _find(shop.orders, "id", order_id) or {"error": f"no order {order_id}"}

        @fathom_trace(client=client, kind="retrieval")
        def get_policy(category):
            policy = shop.policies.get(category)
            return {**policy, "rules": RULES} if policy else {"error": f"categories are {sorted(shop.policies)}"}

        @fathom_trace(client=client, kind="processing")
        def note(question, answer):
            return {"noted": f"{question} {answer}"}

        @fathom_trace(client=client, kind="processing")
        def calculate(expression):
            try:
                return {"result": round(_arithmetic(expression), 2)}
            except (ValueError, SyntaxError, ZeroDivisionError, OverflowError) as error:
                return {"error": f"cannot calculate: {error}"}

        # In a real shop these two would write. Here they only end the case, so a replay may run them.
        @fathom_trace(client=client, kind="tool_call", side_effects="none")
        def issue_refund(order_id, amount):
            return {"refunded": round(float(amount), 2)}

        @fathom_trace(client=client, kind="tool_call", side_effects="none")
        def refuse(reason):
            return {"refunded": 0.0}

        used = (find_customer, list_orders, get_order, get_policy, note, calculate, issue_refund, refuse)
        return {tool.__name__: tool for tool in used}

    async def ask(self, messages: list[dict]):
        """One call to the model."""
        return await self.llm.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=250,
            response_format={"type": "json_schema", "json_schema": {"name": "action", "schema": ACTION_SCHEMA}},
            extra_body={"chat_template_kwargs": {"enable_thinking": False}, "cache_prompt": True},
        )

    async def handle(self, shop: Shop, message: str) -> float | None:
        tools = self.tools(shop)
        messages = [{"role": "system", "content": self.prompt}, {"role": "user", "content": message}]
        for _ in range(MAX_TURNS):
            reply = (await self.decide(messages)).choices[0].message.content
            messages.append({"role": "assistant", "content": reply})
            try:
                action = json.loads(reply)
                result = tools[action["tool"]](**action["args"])
            except (ValueError, KeyError, TypeError) as error:  # cut off or malformed: let the model try again
                result = {"error": f"invalid action: {error}"}
            if "refunded" in result:
                return result["refunded"]
            messages.append({"role": "user", "content": json.dumps(result)})
        return None


def make_case(seed: int) -> Case:
    """A repeatable, invented case. Names, prices and rules differ between seeds."""
    rng = random.Random(seed)
    goods = {
        "kitchen": ["blender", "kettle", "toaster", "rice cooker"],
        "audio": ["headphones", "speaker", "microphone", "soundbar"],
        "outdoor": ["tent", "camp stove", "lantern", "backpack"],
        "home": ["desk lamp", "fan", "heater", "clock radio"],
    }
    first = rng.sample(["Ana", "Tomas", "Wei", "Fatima", "Lars", "Chidi", "Mina", "Paulo"], 3)
    last = rng.sample(["Ruiz", "Novak", "Chen", "Haddad", "Berg", "Okafor", "Sato", "Lima"], 3)
    customers = [
        {"id": f"C{rng.randrange(100, 999)}", "name": f"{f} {l}", "email": f"{f}.{l}@example.com".lower(), "member": rng.random() < 0.3}
        for f, l in zip(first, last)
    ]
    policies = {
        category: {"return_window_days": rng.choice([14, 30, 45, 60]), "restocking_fee_percent": rng.choice([5, 10, 15, 20, 25])}
        for category in goods
    }
    category = rng.choice(list(goods))
    wanted = rng.choice(goods[category])
    months = [("June", 5, 28), ("May", 32, 58), ("April", 63, 88)]
    rng.shuffle(months)
    ids = rng.sample(range(1000, 9999), 4)

    def item(name, kind):
        return {"sku": f"{name[:3].upper()}{rng.randrange(10, 99)}", "name": name, "category": kind, "price": rng.randrange(1500, 24000) / 100}

    def other():
        kind = rng.choice([k for k in goods if k != category])
        return item(rng.choice(goods[kind]), kind)

    orders = []
    for index, (month, low, high) in enumerate(months):
        items = [item(wanted, category)] if index < 2 else [other()]  # the same thing was bought twice
        items += [other() for _ in range(rng.choice([0, 1, 1, 2]))]
        rng.shuffle(items)
        orders.append({"id": f"O{ids[index]}", "customer_id": customers[0]["id"], "month": month,
                       "delivered_days_ago": rng.randrange(low, high), "shipping_fee": rng.randrange(300, 1500) / 100, "items": items})
    orders.append({"id": f"O{ids[3]}", "customer_id": customers[1]["id"], "month": "June", "delivered_days_ago": 9,
                   "shipping_fee": 4.5, "items": [item(wanted, category)]})
    order = orders[0]
    returned = next(i for i in order["items"] if i["name"] == wanted)
    opened, damaged = rng.choice([(False, False), (True, False), (True, False), (True, True)])
    rng.shuffle(orders)
    rng.shuffle(customers)
    owner = _find(customers, "id", order["customer_id"])
    condition = {
        (False, False): "I never opened it.",
        (True, False): "I opened it and tried it, it works, I just don't want it.",
        (True, True): "It was already damaged when I opened the box.",
    }[opened, damaged]
    message = rng.choice([
        "Hello, this is {name} ({email}). I want to return the {item} from my {month} order. {condition}",
        "Hi, can I get my money back for the {item} I bought in {month}? {condition} My email is {email}.",
        "{condition} I mean the {item} from {month}. Please refund me. {name}, {email}",
    ]).format(name=owner["name"], email=owner["email"], item=wanted, month=order["month"], condition=condition)
    returning = {"order_id": order["id"], "sku": returned["sku"], "opened": opened, "damaged": damaged}
    return Case(Shop("2026-06-30", customers, orders, policies, returning), message)


def _find(rows, key, value):
    return next((row for row in rows if row[key] == value), None)


_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.USub: operator.neg}


def _arithmetic(expression: str) -> float:
    def value(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](value(node.left), value(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](value(node.operand))
        raise ValueError("only numbers and + - * / ( )")

    return float(value(ast.parse(expression[:200], mode="eval").body))


async def main():
    parser = argparse.ArgumentParser(description="Run one refund case, and find the cause if it goes wrong.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    parser.add_argument("--model", default="local")
    parser.add_argument("--endpoint", default="http://localhost:8000/api/v1", help="Fathom backend")
    parser.add_argument("--case", type=int, default=0)
    args = parser.parse_args()

    client = FathomClient(endpoint=args.endpoint)
    desk, case = RefundDesk(client, args.base_url, args.model), make_case(args.case)
    correct = case.shop.correct_refund()
    recording = await record_async(desk.handle, case.shop, case.message)
    print(case.message)
    for step in recording.steps:
        print(f"{step.index:3} {step.name:14} {_brief(step)}")
    print(f"refunded {recording.result}, correct is {correct}")
    if recording.result != correct:
        cause = await find_cause_async(recording, lambda run: run.result != correct)
        print(cause.explanation)
    client.shutdown()


def _brief(step) -> str:
    output = step.output.choices[0].message.content if step.kind == "llm_call" else json.dumps(step.output)
    return output[:150]


if __name__ == "__main__":
    asyncio.run(main())
