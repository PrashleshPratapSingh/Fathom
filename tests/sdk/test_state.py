"""Copying an agent: its memory is its own, its connections are shared."""

import asyncio
import threading

import pytest

from fathom_sdk import fathom_trace, record
from fathom_sdk.state import copy_agent


class Connection:
    closed = 0

    def close(self):
        pass

    def __del__(self):
        Connection.closed += 1


class Memory:
    def __init__(self, connection):
        self.messages = ["hello"]
        self.connection = connection


class Agent:
    def __init__(self):
        self.connection = Connection()
        self.memory = Memory(self.connection)
        self.lock = threading.Lock()
        self.model = lambda prompt: prompt

    def run(self):
        return self.memory.messages


def test_memory_is_copied_and_connections_are_shared():
    agent = Agent()
    twin = copy_agent(agent.run).__self__
    twin.memory.messages.append("only in the copy")
    assert agent.memory.messages == ["hello"]
    assert twin.connection is twin.memory.connection is agent.connection
    assert twin.lock is agent.lock
    assert twin.model is agent.model
    del twin
    assert Connection.closed == 0


def test_an_attribute_that_cannot_be_copied_does_not_keep_the_others_shared():
    class Stubborn:
        def __deepcopy__(self, memo):
            raise TypeError("no")

    agent = Agent()
    agent.stubborn = Stubborn()
    twin = copy_agent(agent.run).__self__
    twin.memory.messages.append("only in the copy")
    assert agent.memory.messages == ["hello"]
    assert twin.stubborn is agent.stubborn


def test_functions_and_class_methods_stay_as_they_are():
    class Factory:
        @classmethod
        def run(cls):
            return cls

    def function():
        pass

    assert copy_agent(function) is function
    assert copy_agent(Factory.run)() is Factory


def test_an_agent_that_is_an_object_is_copied():
    class Callable_:
        def __init__(self):
            self.seen = []

        def __call__(self):
            self.seen.append(1)

    agent = Callable_()
    copy_agent(agent)()
    assert agent.seen == []


def test_methods_kept_as_attributes_belong_to_the_copy(client):
    class Desk:
        def __init__(self):
            self.messages = []
            self.traced = fathom_trace(client=client)(self.add)
            self.tools = {"add": self.add}

        def add(self, text):
            self.messages.append(text)

    desk = Desk()
    twin = copy_agent(copy_agent(desk).add).__self__  # a copy can be copied again
    twin.traced("a")
    twin.tools["add"]("b")
    assert twin.messages == ["a", "b"]
    assert desk.messages == []


def _in_a_dict(desk, client):
    desk.tools = {"add": lambda text: desk.messages.append(text)}


def _traced(desk, client):
    @fathom_trace(client=client)
    def decide(text):
        return desk.messages.append(text)

    desk.decide = decide


def _two_functions_deep(desk, client):
    def add(text):
        desk.messages.append(text)

    desk.decide = lambda text: add(text)


@pytest.mark.parametrize("give_tools", [_in_a_dict, _traced, _two_functions_deep])
def test_an_agent_whose_own_functions_point_back_to_it_is_not_split_in_two(client, give_tools):
    class Desk:
        messages = []

    desk = Desk()
    give_tools(desk, client)
    assert copy_agent(desk) is desk


def test_the_client_is_never_copied(client):
    class Agent:
        def __init__(self):
            self.client = client

    assert copy_agent(Agent()).client is client


def test_an_agent_with_a_method_called_ainvoke_is_still_copied(client):
    """Only LangChain's own objects are shared between runs."""

    class Agent:
        def __init__(self):
            self.count = 0

        async def ainvoke(self):
            self.count += 1
            return self.count

    agent = Agent()
    recording = record(lambda agent: asyncio.run(agent.ainvoke()), agent)
    assert recording.replay(None).result == recording.result == 1
