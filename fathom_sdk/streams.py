"""Traced functions that yield their result piece by piece.

In ordinary use every piece is passed on as it comes, and the span is written at the end.
While recording or replaying, the stream is read to its end before the agent gets the
first piece. Only then is it one step that finished before the agent's next step.
"""

from contextvars import Context, copy_context


def drain(stream, name: str) -> list:
    """All pieces of a generator, or of the list that stands in for one."""
    returned = None

    def pieces():
        nonlocal returned
        returned = yield from stream

    found = list(pieces())
    if returned is not None:
        raise TypeError(f"'{name}' yields and also returns a value, which a recording cannot keep: yield it instead")
    return found


async def drain_async(stream, name: str) -> list:
    return [piece async for piece in stream] if hasattr(stream, "__aiter__") else drain(stream, name)


def pass_on(call):
    """Yield the pieces of a traced call as they come.

    The function runs in a context of its own. Otherwise the reader's steps, made
    between two pieces, would look like children of the stream.
    """
    context, error, sent = copy_context(), None, None
    call.result = []
    stream = call.function(*call.args, **call.kwargs)  # wrong arguments fail here; nothing has run yet
    context.run(call.__enter__)
    try:
        while True:
            try:
                piece = context.run(stream.send, sent)
            except StopIteration as end:
                return end.value
            call.result.append(piece)
            sent = yield piece
    except GeneratorExit:  # the reader has had enough
        raise
    except BaseException as raised:
        error = raised
        raise
    finally:
        context.run(stream.close)
        context.run(call.__exit__, type(error) if error else None, error, None)


async def pass_on_async(call):
    """`pass_on` for async generators."""
    context, error, sent = copy_context(), None, None
    call.result = []
    stream = call.function(*call.args, **call.kwargs)  # wrong arguments fail here; nothing has run yet
    context.run(call.__enter__)
    try:
        while True:
            try:
                piece = await _Within(context, stream.asend(sent))
            except StopAsyncIteration:
                return
            call.result.append(piece)
            sent = yield piece
    except GeneratorExit:
        raise
    except BaseException as raised:
        error = raised
        raise
    finally:
        try:
            await _Within(context, stream.aclose())
        finally:
            context.run(call.__exit__, type(error) if error else None, error, None)


class _Within:
    """Awaits something in a given context, without a task of its own."""

    def __init__(self, context: Context, awaitable):
        self.context, self.steps = context, awaitable.__await__()

    def __await__(self):
        resume, value = self.steps.send, None
        while True:
            try:
                waiting_for = self.context.run(resume, value)
            except StopIteration as end:
                return end.value
            try:
                resume, value = self.steps.send, (yield waiting_for)
            except BaseException as error:  # a cancelled task, for example
                resume, value = self.steps.throw, error
