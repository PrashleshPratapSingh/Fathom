"""Record one run of an agent, then run the agent's real code again from any step.

    recording = record(agent, "order A1")
    replay = recording.replay(from_step=3)                       # steps 0-2 restored, 3 onwards live
    replay = recording.replay(3, Change(output="another plan"))  # what if step 3 had said this?

The agent function itself runs every time. Steps that had finished before step 3
started do not run: they hand back what they returned in the recording. So the code
reaches step 3 in the same state as before, without paying for the earlier calls.

Steps marked `side_effects="write"` or "unknown" are never carried out during a replay.
A write identical to a recorded one returns its recorded result. Any other write stops
the replay and is reported in `stopped_at`, unless `simulate` supplies a stand-in.

Code between traced steps does run again, so anything it changes in the outside world
belongs in a traced step. An agent that is a method, or an object, starts every replay
with the attributes it had when the recording began.

Steps are listed branch by branch. When an agent does several things at once, replaying
from a step in one branch restores the branches before it and runs the ones after it.
"""

import asyncio
import copy
import hashlib
import inspect
import json
import random
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from fathom_sdk import clock, codec
from fathom_sdk.context import current_run_id, current_session
from fathom_sdk.loops import drive, settle
from fathom_sdk.serialize import to_plain
from fathom_sdk.state import copy_agent, copy_value
from fathom_sdk.threads import follow

_NOTHING = object()
_FORMAT = 1
_OTHER_PATH = (
    "The code between the traced steps did not do the same as in the recording. It may use something random, or the "
    "agent remembers something from the run before. Trace what decides this, or create the agent inside the recorded function"
)

# Names and positions of the enclosing steps, e.g. (("plan", 0), ("ask", 1)).
_path: ContextVar[tuple] = ContextVar("fathom_step_path", default=())


class ReplayError(Exception):
    """The recording cannot be replayed as asked."""


MODEL_CALLS = ("llm_call", "agent_decision")


@dataclass(frozen=True)
class Change:
    """What to do differently at the step a replay starts from.

    `output` makes the step return this value without running. `input` replaces some of
    its arguments and runs it. With neither, the step simply runs again.

    `every` reaches further: it gets the arguments of each model call from that step on, and returns the ones to
    replace. This is how to try a new sentence in a prompt that the agent uses in several calls.
    """

    output: Any = _NOTHING
    input: dict | None = None
    every: Callable[[dict], dict] | None = None


@dataclass
class Step:
    """One traced call, as recorded."""

    index: int
    path: tuple
    name: str
    kind: str
    side_effects: str
    input: dict
    output: Any = None
    error: BaseException | None = None
    started: int = 0
    finished: float = float("inf")  # order of events, not clock time
    has_children: bool = False
    copyable: bool = True
    random_after: Any = None  # set when the step itself drew random numbers
    span_id: UUID | None = None


@dataclass
class Call:
    """One traced call from the point where a replay went live."""

    how: str  # "ran", "simulated", "edited" (output given), "reused" (recorded write) or "stopped"
    step: Any  # what the tracer knows about the function
    path: tuple
    input: dict
    recorded: Step | None  # its counterpart in the recording
    output: Any = None
    error: BaseException | None = None
    started_at: datetime = field(default_factory=clock.now)
    latency_ms: float = 0.0

    @property
    def name(self) -> str:
        return self.step.name

    @property
    def kind(self) -> str:
        return self.step.kind


@dataclass
class Replay:
    """How the agent behaved this time. `args` and `kwargs` are what it was called with, as in the recording."""

    result: Any = None
    error: BaseException | None = None
    from_step: int | None = None
    stopped_at: Call | None = None
    calls: list[Call] = field(default_factory=list)
    restored: int = 0
    changed_inputs: list[int] = field(default_factory=list)  # restored steps that were called differently
    args: tuple = ()
    kwargs: dict = field(default_factory=dict)

    @property
    def live(self) -> list[Call]:
        """The calls that really ran, or a stand-in for them."""
        return [call for call in self.calls if call.how in ("ran", "simulated")]


@dataclass(frozen=True)
class Certificate:
    """Whether restoring every step really brings the agent back to the same place."""

    steps: int
    restored: int
    changed_inputs: list[int]
    same_result: bool

    @property
    def exact(self) -> bool:
        return self.same_result and self.restored == self.steps and not self.changed_inputs


class Recording:
    """A finished run that can be replayed."""

    def __init__(self, agent: Callable, args: tuple, kwargs: dict):
        self.agent = agent  # copied for every replay, because running it may change it
        self.args = args
        self.kwargs = kwargs
        self.steps: list[Step] = []
        self.result: Any = None
        self.error: BaseException | None = None
        self.run_id: UUID | None = None
        self.random_before = _random_state()
        self.uses_random = False  # whether the run drew from Python's or numpy's generator
        self.is_async: bool | None = None  # known after the first run

    # ── Replaying ──

    def replay(
        self,
        from_step: int | None = None,
        change: Change = Change(),
        *,
        simulate: dict[str, Callable] | None = None,
        seed: int | None = None,
    ) -> Replay:
        """Run the agent again. Without `from_step`, every step is restored.

        Args:
            from_step: The first step that runs live.
            change: What to do differently at that step.
            simulate: Stand-ins for steps that write, by step name.
            seed: Makes Python's `random` repeatable after the cut. Fresh by default.
        """
        return run_sync(self._replay(from_step, change, simulate, seed))

    async def replay_async(
        self,
        from_step: int | None = None,
        change: Change = Change(),
        *,
        simulate: dict[str, Callable] | None = None,
        seed: int | None = None,
    ) -> Replay:
        """`replay` for async agents, when an event loop is already running."""
        return await self._replay(from_step, change, simulate, seed)

    def certify(self) -> Certificate:
        """Restore every step while running all code between them, and compare."""
        return run_sync(self.certify_async())

    async def certify_async(self) -> Certificate:
        session = _ReplaySession(self, None, Change(), {}, None, open_containers=True)
        replay = await session.run()
        return Certificate(
            steps=sum(not session.opens(step) for step in self.steps),
            restored=replay.restored,
            changed_inputs=replay.changed_inputs,
            same_result=_outcome(replay) == _outcome(self),
        )

    async def _replay(self, from_step, change, simulate, seed) -> Replay:
        if from_step is not None and not 0 <= from_step < len(self.steps):
            raise ReplayError(f"there is no step {from_step}: the recording has {len(self.steps)} steps")
        return await _ReplaySession(self, from_step, change, simulate or {}, seed).run()

    # ── Saving ──

    def save(self, path: Path | str):
        """Write the recording as JSON. It holds the real step outputs, so treat it as private data."""

        def pack(where, value):
            try:
                return codec.encode(value)
            except codec.Unsupported as error:
                raise ReplayError(f"{where} holds a {error}, which cannot be saved") from None

        steps = []
        for step in self.steps:
            if not step.copyable:
                raise ReplayError(f"the output of step {step.index} '{step.name}' cannot be copied or saved")
            fields = {k: getattr(step, k) for k in ("name", "kind", "side_effects", "input", "started", "has_children")}
            fields["path"] = [list(part) for part in step.path]
            fields["span_id"] = str(step.span_id) if step.span_id else None
            fields["finished"] = None if step.finished == float("inf") else step.finished
            fields["output"] = pack(f"the output of step {step.index} '{step.name}'", step.output)
            fields["error"] = pack("", step.error)
            fields["random_after"] = pack("", step.random_after)
            steps.append(fields)
        data = {
            "format": _FORMAT,
            "run_id": str(self.run_id) if self.run_id else None,
            "args": pack("the agent's arguments", self.args),
            "kwargs": pack("the agent's arguments", self.kwargs),
            "result": pack("the agent's result", self.result),
            "error": pack("", self.error),
            "random_before": pack("", self.random_before),
            "uses_random": self.uses_random,
            "steps": steps,
        }
        Path(path).write_text(json.dumps(data), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | str, agent: Callable) -> "Recording":
        """Read a saved recording. `agent` is the function that was recorded."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("format") != _FORMAT:
            raise ReplayError(f"{path} was written by another version of Fathom")
        recording = cls(agent, codec.decode(data["args"]), codec.decode(data["kwargs"]))
        recording.run_id = UUID(data["run_id"]) if data["run_id"] else None
        recording.result = codec.decode(data["result"])
        recording.error = codec.decode(data["error"])
        recording.random_before = codec.decode(data["random_before"])
        recording.uses_random = data.get("uses_random", True)  # older files do not say
        for index, fields in enumerate(data["steps"]):
            fields["path"] = tuple(tuple(part) for part in fields["path"])
            fields["span_id"] = UUID(fields["span_id"]) if fields["span_id"] else None
            fields["finished"] = float("inf") if fields["finished"] is None else fields["finished"]
            for name in ("output", "error", "random_after"):
                fields[name] = codec.decode(fields[name])
            recording.steps.append(Step(index=index, **fields))
        return recording


def record(agent: Callable, *args, **kwargs) -> Recording:
    """Run `agent(*args, **kwargs)` once and keep what every traced step returned.

    If the agent raises, the exception is kept in `recording.error` instead of propagating.
    """
    return run_sync(record_async(agent, *args, **kwargs))


async def record_async(agent: Callable, *args, **kwargs) -> Recording:
    """`record` for async agents, when an event loop is already running."""
    return await _RecordSession(agent, args, kwargs).run()


# ── Sessions: what happens at each traced call while recording or replaying ──


class _Session:
    def __init__(self):
        self.seen = Counter()
        self.clock = 0
        self.lock = threading.RLock()  # the agent may use threads

    def tick(self) -> int:
        with self.lock:
            self.clock += 1
            return self.clock

    def next_path(self, name: str) -> tuple:
        """Identify a call by where it is made, so parallel calls match whatever order they finish in."""
        parent = _path.get()
        with self.lock:
            position = self.seen[parent, name]
            self.seen[parent, name] += 1
        return (*parent, (name, position))

    def enter_thread(self):
        """Give each thread a place of its own, counted where it was started. Threads run in any order."""
        _path.set(self.next_path("<thread>"))

    def enter_task(self, name: str):
        """The same for asyncio tasks."""
        _path.set(self.next_path(f"<task {name}>"))

    @contextmanager
    def creating_task(self, name: str):
        """A task without a context of its own takes over the one it is created in."""
        before = _path.get()
        self.enter_task(name)
        try:
            yield
        finally:
            _path.set(before)

    def run_thread(self, context, run):
        try:
            context.run(run)
        except Stop:  # known to the session already; not an error to print
            pass

    async def call_agent(self, agent, args, kwargs) -> tuple[Any, BaseException | None]:
        follow()
        token, path_token = current_session.set(self), _path.set(())
        try:
            value = agent(*_copy(args), **_copy(kwargs))
            self.recording.is_async = inspect.isawaitable(value)
            return await settle(value), None
        except (Stop, Exception) as error:
            return None, error
        finally:
            _path.reset(path_token)
            current_session.reset(token)


class _RecordSession(_Session):
    """Lets every call through and keeps its result."""

    replaying = False

    def __init__(self, agent, args, kwargs):
        super().__init__()
        self.agent = agent
        self.recording = Recording(copy_agent(agent), args, kwargs)
        self.by_path: dict[tuple, Step] = {}
        self.client = None

    async def run(self) -> Recording:
        recording = self.recording
        recording.args, recording.kwargs = _copy(recording.args), _copy(recording.kwargs)
        recording.run_id = current_run_id.get()
        recording.result, recording.error = await self.call_agent(self.agent, recording.args, recording.kwargs)
        recording.uses_random = _random_state() != recording.random_before
        recording.result = _copy(recording.result)
        self.sort_steps()
        if self.client:
            self.client.finish_run(recording.run_id, "failed" if recording.error else "completed")
        return recording

    def sort_steps(self):
        """List parallel branches one after another, so that "before this step" has one meaning."""
        steps, first = self.recording.steps, {}
        for step in steps:
            for part in _prefixes(step.path):
                first.setdefault(part, step.started)
        steps.sort(key=lambda step: [first[part] for part in _prefixes(step.path)])
        for index, step in enumerate(steps):
            step.index = index

    def run_id_for(self, client) -> UUID:
        """All steps of a recording belong to one run, opened by the first of them."""
        if self.recording.run_id is None:
            self.client = client
            self.recording.run_id = client._open_run(getattr(self.recording.agent, "__name__", "agent"))
        return self.recording.run_id

    def begin(self, call):
        step, steps = call.step, self.recording.steps
        inputs = to_plain(call.arguments)
        with self.lock:
            call.recorded = Step(len(steps), self.next_path(step.name), step.name, step.kind, step.side_effects,
                                 inputs, started=self.tick(), span_id=call.id)
            steps.append(call.recorded)
            self.by_path[call.recorded.path] = call.recorded
            if parent := enclosing(call.recorded.path, self.by_path):
                parent.has_children = True
        call.path_token = _path.set(call.recorded.path)
        call.random_before = _random_state()

    def end(self, call, result, error):
        _path.reset(call.path_token)
        recorded = call.recorded
        recorded.finished = self.tick()
        recorded.error = error
        state = _random_state()
        if state != call.random_before:
            recorded.random_after = state
        try:
            recorded.output = copy.deepcopy(result)
        except Exception:
            recorded.output, recorded.copyable = result, False


class _ReplaySession(_Session):
    """Restores what lies before the cut and lets the rest run, except new writes."""

    replaying = True

    def __init__(self, recording: Recording, from_step, change, simulate, seed, open_containers=False):
        super().__init__()
        self.recording = recording
        self.cut = None if from_step is None else recording.steps[from_step]
        self.change = change
        self.simulate = simulate
        self.seed = seed
        self.open_containers = open_containers
        self.by_path = {step.path: step for step in recording.steps}
        self.first_step = {}  # of every branch: the index of the first step in it
        for step in recording.steps:
            for part in _prefixes(step.path):
                self.first_step.setdefault(part, step.index)
        self.live = False
        # Nothing lies before the first step. So the agent may take any path from there, as a fixed agent often does.
        self.reached_cut = from_step == 0 and change.output is _NOTHING and not change.input
        self.stop: Stop | None = None
        self.replay = Replay(from_step=from_step, args=recording.args, kwargs=recording.kwargs)

    async def run(self) -> Replay:
        outside = _random_state()
        _set_random_state(self.recording.random_before)
        try:
            recording, replay = self.recording, self.replay
            agent = copy_agent(recording.agent)
            replay.result, replay.error = await self.call_agent(agent, recording.args, recording.kwargs)
        finally:
            _set_random_state(outside)
        if self.stop:  # even if the agent caught it
            if self.stop.reason:
                raise ReplayError(self.stop.reason)
            replay.result, replay.error, replay.stopped_at = None, None, self.stop.call
        elif self.cut and not self.reached_cut:
            raise ReplayError(f"the agent finished without reaching step {self.cut.index} '{self.cut.name}'. {_OTHER_PATH}")
        return replay

    def opens(self, step: Step) -> bool:
        """Certifying runs the code inside enclosing steps too, unless that step may write."""
        return self.open_containers and step.has_children and step.side_effects in ("none", "read")

    def is_past(self, step: Step) -> bool:
        """Whether this step lies before the cut, and does not contain it."""
        if self.cut is None:
            return True
        return step.index < self.cut.index and step.finished != float("inf") and not _contains(step.path, self.cut.path)

    def is_future(self, path: tuple) -> bool:
        """Whether an unrecorded call belongs after the cut: that has run, or the call is in a later branch."""
        if self.reached_cut:
            return True
        known = next((part for part in reversed(_prefixes(path)) if part in self.first_step), ())
        return self.cut is not None and not _contains(known, self.cut.path) and self.first_step[known] > self.cut.index

    def go_live(self):
        """From here on nothing is repeated, so neither are Python's random numbers."""
        if self.live:
            return
        self.live = True
        random.seed(self.seed)
        if "numpy" in sys.modules:
            sys.modules["numpy"].random.seed(None if self.seed is None else self.seed % 2**32)

    def halt(self, reason=None, call=None):
        self.stop = Stop(reason, call)
        raise self.stop

    def begin(self, call: "ReplayCall"):
        if self.stop:
            raise self.stop
        step = call.step
        path = self.next_path(step.name)
        recorded = self.by_path.get(path)
        call.path_token = _path.set(path)
        plain = to_plain(call.arguments)

        if recorded is self.cut and recorded is not None:
            self.reached_cut = True
            self.go_live()
            if self.change.output is not _NOTHING:
                self.note("edited", call, path, plain, recorded)
                return call.give(_copy(self.change.output))
            if self.change.input:
                call.replace_arguments(self.change.input)
                plain = to_plain(call.arguments)
        elif recorded is None and not self.is_future(path):
            self.halt(f"the agent called '{step.name}', which was not recorded at this point. {_OTHER_PATH}")
        elif recorded and self.is_past(recorded):
            if fingerprint(plain) != fingerprint(recorded.input):
                self.replay.changed_inputs.append(recorded.index)
            if not self.opens(recorded):
                return self.restore(call, recorded)
            return
        elif recorded is None or not _contains(recorded.path, self.cut.path):
            self.go_live()

        if self.change.every and step.kind in MODEL_CALLS:
            call.replace_arguments(self.change.every(plain))
            plain = to_plain(call.arguments)

        how = "ran"
        if step.side_effects in ("write", "unknown") and not (recorded and recorded.has_children):
            if step.name in self.simulate:
                call.function = self.simulate[step.name]
                how = "simulated"
            elif same := self.same_write(step.name, plain):
                self.note("reused", call, path, plain, recorded)
                return self.restore(call, same)
            else:
                self.note("stopped", call, path, plain, recorded)
                self.halt(call=call.live)
        self.note(how, call, path, plain, recorded)

    def note(self, how, call, path, plain, recorded):
        call.live = Call(how, call.step, path, plain, recorded)
        call.clock = time.perf_counter()
        self.replay.calls.append(call.live)

    def same_write(self, name, plain) -> Step | None:
        wanted = fingerprint(plain)
        return next((s for s in self.recording.steps if s.name == name and fingerprint(s.input) == wanted), None)

    def restore(self, call: "ReplayCall", recorded: Step):
        if not recorded.copyable:
            self.halt(
                f"step {recorded.index} '{recorded.name}' returned a value that cannot be copied. "
                "If it is a stream, trace a function that yields its pieces"
            )
        self.replay.restored += 1
        if recorded.random_after is not None and not self.live:
            _set_random_state(recorded.random_after)
        if recorded.error:
            if call.live:
                call.live.error = recorded.error
            raise _copy_error(recorded.error)
        call.give(_copy(recorded.output))

    def end(self, call: "ReplayCall", result, error):
        if call.live:
            call.live.output, call.live.error = result, error
            call.live.latency_ms = round((time.perf_counter() - call.clock) * 1000, 2)


class ReplayCall:
    """Stands where the tracer's own recording of a call would be, while replaying."""

    def __init__(self, session: _ReplaySession, step, args, kwargs):
        self.session = session
        self.step = step
        self.args, self.kwargs = args, kwargs
        self.arguments = step.arguments(args, kwargs)
        self.function = step.function
        self.live: Call | None = None
        self.path_token = None
        self.done = False
        self.result = None

    def give(self, value):
        self.done, self.result = True, value

    def replace_arguments(self, new: dict):
        bound = self.step.signature.bind(*self.args, **self.kwargs)
        bound.apply_defaults()
        new, extra = _copy(new), self.step.extra
        unknown = set(new) - set(bound.arguments) | {extra} & set(new)
        if unknown and not extra:
            self.session.halt(f"step '{self.step.name}' has no argument {sorted(unknown)}")
        if unknown:
            bound.arguments[extra] = {**bound.arguments[extra], **{name: new.pop(name) for name in unknown}}
        bound.arguments.update(new)
        self.args, self.kwargs = bound.args, bound.kwargs
        self.arguments = self.step.arguments(self.args, self.kwargs)

    def __enter__(self):
        try:
            self.session.begin(self)
        except BaseException:
            self._leave()
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        self._leave()
        self.session.end(self, self.result, exc)
        return False

    def _leave(self):
        if self.path_token:
            _path.reset(self.path_token)


class Stop(BaseException):
    """Unwinds the agent. Not an Exception, so an agent's own error handling does not catch it."""

    def __init__(self, reason: str | None, call: Call | None):
        super().__init__(reason)
        self.reason, self.call = reason, call


def why_stopped(call: Call) -> str:
    """What to tell the user when a replay stopped before `call`."""
    simulate = f"Pass simulate={{'{call.name}': ...}} to say what it would return"
    if call.step.side_effects == "write":
        return f"'{call.name}' writes, so it was not run. {simulate}"
    return (
        f"Fathom does not know whether '{call.name}' changes anything, so it was not run. "
        f'If it only reads, declare it as "read". If it writes: {simulate[0].lower()}{simulate[1:]}'
    )


# ── Helpers ──


def _prefixes(path: tuple) -> list[tuple]:
    return [path[:length] for length in range(1, len(path) + 1)]


def _contains(outer: tuple, inner: tuple) -> bool:
    return inner[: len(outer)] == outer


def enclosing(path: tuple, by_path: dict):
    """What `by_path` holds for the nearest step around `path`, if any. Threads and tasks in between are not steps."""
    while path := path[:-1]:
        if path in by_path:
            return by_path[path]
    return None


def fingerprint(plain) -> str:
    """Identify a value that `to_plain` produced."""
    return hashlib.sha256(json.dumps(plain, sort_keys=True).encode()).hexdigest()


def _outcome(run: Recording | Replay) -> tuple:
    return fingerprint(to_plain(run.result)), type(run.error), str(run.error)


def run_sync(coroutine):
    """Run a coroutine from ordinary code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return drive(coroutine)
    coroutine.close()
    raise ReplayError("an event loop is already running here: use the _async version and await it")


def _copy(value):
    try:
        return copy_value(value)
    except Exception:  # live objects such as clients are shared, not copied
        return value


def _copy_error(error: BaseException) -> BaseException:
    try:
        return copy.copy(error).with_traceback(None)
    except Exception:
        return error.with_traceback(None)


@contextmanager
def python_random_kept():
    """Leave the generators as they were, however many replays used them in between."""
    before = _random_state()
    try:
        yield
    finally:
        _set_random_state(before)


def _random_state() -> tuple:
    numpy = sys.modules.get("numpy")
    if numpy is None:
        return random.getstate(), None
    kind, keys, *rest = numpy.random.get_state()
    return random.getstate(), (kind, tuple(keys.tolist()), *rest)


def _set_random_state(state: tuple):
    random.setstate(state[0])
    if state[1] is not None and "numpy" in sys.modules:
        sys.modules["numpy"].random.set_state(state[1])
