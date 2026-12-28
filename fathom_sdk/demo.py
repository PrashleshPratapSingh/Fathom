"""`fathom demo`: a small agent fails, and Fathom finds out why. No server, no API key, a few seconds.

The agent is ordinary code. Its "model" draws from Python's `random` instead of asking a real one.
"""

import random

from fathom_sdk.cause import find_cause
from fathom_sdk.client import FathomClient
from fathom_sdk.estimate import estimate_cost
from fathom_sdk.replay import record
from fathom_sdk.tracer import fathom_trace

HOTELS = {"Lutetia": {"price": 120, "free": 0}, "Marais": {"price": 180, "free": 3}, "Bastille": {"price": 150, "free": 2}}
QUESTION = "Book the cheapest free hotel in Paris"
RIGHT = "Bastille is booked."
_client = FathomClient(enabled=False)


@fathom_trace(client=_client, kind="llm_call")
def plan(question):
    return {"city": question.split()[-1], "cheapest": True}


@fathom_trace(client=_client, kind="retrieval")
def search_hotels(city):
    return HOTELS


@fathom_trace(client=_client, kind="llm_call")
def choose_hotel(hotels):
    """Sometimes it forgets to look whether a room is free, as a language model does."""
    careful = random.random() < 0.85
    return min((name for name in hotels if hotels[name]["free"] or not careful), key=lambda name: hotels[name]["price"])


@fathom_trace(client=_client, kind="llm_call")
def write_answer(hotel):
    return f"{hotel} is booked."


def agent(question):
    return write_answer(choose_hotel(search_hotels(plan(question)["city"])))


def failed(run):
    return run.result != RIGHT


def run_demo(show=print, seed: int | None = None):
    """Tell the story in the terminal. Returns the cause."""
    if seed is not None:
        random.seed(seed)
    recording = record(agent, QUESTION)
    while not failed(recording):
        recording = record(agent, QUESTION)

    show(f'An agent was asked: "{QUESTION}".')
    show(f'It answered: "{recording.result}" That hotel has no free room. Right would be: "{RIGHT}"\n')
    show("What it did:")
    for step in recording.steps:
        show(f"  {step.index}  {step.name:<14} {step.output}" if step.kind != "retrieval" else f"  {step.index}  {step.name:<14} found {len(step.output)} hotels")
    show(f"\nWhat the search will cost: {estimate_cost(recording)}\n")

    cause = find_cause(recording, failed, seed=seed)
    show("Replays from each step ('x' failed, 'o' came out right):")
    for step in recording.steps:
        bad, tried = cause.restarts.get(step.index, (0, 0))
        show(f"  {step.index}  {step.name:<14} {'x' * bad}{'o' * (tried - bad)}")
    show(f"\n{cause.explanation}")
    show("\nTo try it on your own agent: https://github.com/abhishektiwari8626-ctrl/Fathom#use-it-on-your-own-agent")
    return cause
