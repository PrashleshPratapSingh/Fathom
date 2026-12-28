"""What will `find_cause` cost on this run? Known before a single replay.

    print(estimate_cost(recording))
    # Usually 9 to 33 replays, at most 100. That is 40 to 150 model calls, and never more than 1100.
"""

import random
from dataclasses import dataclass

from fathom_sdk.cause import costs_from_each_step
from fathom_sdk.replay import Recording
from fathom_sdk.search import StepSearch
from fathom_sdk.tracer import usage_of

_TRIES = 6  # made-up guilty steps, spread over the run
_REDONE, _KEPT = 0.3, 0.95  # how often such a run fails when its guilty step is done again, and when it is kept
_PROOF = 8  # replays a proof usually takes at these rates


@dataclass(frozen=True)
class CostEstimate:
    """Low is for a mistake the agent always repeats, high for a step that decided. Neither is a promise; `most` is."""

    replays_low: int
    replays_high: int
    replays_most: int
    model_calls_low: int
    model_calls_high: int
    model_calls_most: int
    tokens_low: int | None = None  # None when the recorded answers do not say how many tokens they used
    tokens_high: int | None = None
    tokens_most: int | None = None

    def price(self, per_million_tokens: float) -> tuple[float, float, float] | None:
        """Low, high and most, in the currency of the price."""
        if self.tokens_most is None:
            return None
        return tuple(tokens * per_million_tokens / 1e6 for tokens in (self.tokens_low, self.tokens_high, self.tokens_most))

    def __str__(self) -> str:
        text = (
            f"Usually {self.replays_low} to {self.replays_high} replays, at most {self.replays_most}. "
            f"That is {self.model_calls_low} to {self.model_calls_high} model calls, and never more than {self.model_calls_most}."
        )
        if self.tokens_most is not None:
            text += f" About {self.tokens_low:,} to {self.tokens_high:,} tokens, at most about {self.tokens_most:,}."
        return text


def estimate_cost(recording: Recording, *, budget: int = 100, confidence: float = 0.95) -> CostEstimate:
    """Estimate what `find_cause` will use on this run, by letting it search made-up failures of the same shape.

    Assumes that a replay makes about as many model calls, of about the same size, as the recorded run did from there on.
    """
    if not recording.steps:
        raise ValueError("the recording has no steps to replay")
    count, weights = len(recording.steps), costs_from_each_step(recording)
    calls = [weight - 1 for weight in weights]
    used = [usage_of(step.output)[0] if step.kind in ("llm_call", "agent_decision") else 0 for step in recording.steps]
    tokens = [sum(used[i:]) for i in range(count)]
    rng = random.Random(0)

    def spend(guilty: int | None) -> list[int]:
        search, starts = StepSearch(count, costs=weights), []
        while len(starts) < budget and not search.is_settled(confidence):
            step = search.next_probe()
            starts.append(step)
            search.update(step, guilty is None or rng.random() < (_REDONE if step <= guilty else _KEPT))
        if guilty is not None:
            starts += [guilty] * (_PROOF // 2) + [min(guilty + 1, count - 1)] * (_PROOF // 2)
        return starts[: budget - 1]

    def total(per_step, starts):
        return sum(per_step[step] for step in starts)

    low = spend(None)
    tries = sorted((spend(int((k + 0.5) * count / _TRIES)) for k in range(_TRIES)), key=lambda starts: total(calls, starts))
    high = tries[_TRIES * 3 // 4]
    if total(calls, high) < total(calls, low):
        low, high = high, low
    known = any(tokens)
    return CostEstimate(
        *sorted((len(low) + 1, len(high) + 1)),  # and one that restores everything, which calls no model
        budget,
        total(calls, low),
        total(calls, high),
        calls[0] * (budget - 1),
        *((total(tokens, low), total(tokens, high), tokens[0] * (budget - 1)) if known else (None, None, None)),
    )
