"""Made-up runs must have exactly the shape they claim, and scores must follow from it."""

import random

import pytest

from benchmarks.compare import World
from benchmarks.simulate import SHAPES, sweep


def made(shape):
    return World(SHAPES[shape](12, random.Random(0)), random.Random(0))


def test_a_cliff_jumps_once():
    world = made("one step, redo nearly always works")
    best = max(world.models, key=world.effect)
    assert world.effect(best) == pytest.approx(0.95, abs=0.03)
    assert sum(world.effect(step) > 0.05 for step in world.models) == 1


def test_erosion_spreads_the_damage_over_three_steps():
    world = made("three steps share the damage")
    drops = [world.effect(step) for step in world.models if world.effect(step) > 0.05]
    assert len(drops) == 3
    assert max(drops) - min(drops) < 0.05


def test_a_mistake_that_is_always_repeated_has_no_step_to_blame():
    world = made("no step, always fails again")
    assert max(map(world.effect, world.models)) == 0


def test_sweep_scores_each_method_on_each_shape():
    lines = sweep(["LLM judge", "Fathom"], ["one step, redo nearly always works"], runs=5, steps=12)
    assert [line["method"] for line in lines] == ["Fathom"]  # there is no judge in a made-up run
    assert lines[0]["right"] >= 0.8
    assert lines[0]["false_proof"] == 0
