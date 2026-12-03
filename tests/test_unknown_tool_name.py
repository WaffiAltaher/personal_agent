"""A call to a tool that isn't bound is answered at once with "no such tool", never put to the owner.

In thread 507058fa-81ca-4e1d-94c0-f16b6b161214 an anthropic: model called a made-up
get_mail_placeholder_skip; the owner was shown an Approval for a call that could not run.
"""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from agent.graph import build_graph
from agent.tools.classification import read_tool, write_action

NO_SUCH_TOOL = (
    "No tool named 'get_mail_placeholder_skip' exists, so this call did not run. "
    "Use only the tools you were given."
)


@read_tool
@tool("list_mail")
async def list_mail() -> str:
    """Lists mail."""
    return "two messages"


@write_action
@tool("send_mail")
async def send_mail() -> str:
    """Sends mail."""
    return "sent"


def _unknown_call(call_id="u1"):
    return {"id": call_id, "name": "get_mail_placeholder_skip", "args": {}}


@pytest.mark.asyncio
async def test_a_made_up_tool_name_is_answered_without_asking_the_owner(scripted_model):
    seen_by_next_call = []

    def next_call(messages):
        seen_by_next_call.extend(messages)
        return AIMessage(content="That last call was a mistake on my side.")

    graph = build_graph(
        checkpointer=InMemorySaver(),
        tools=[list_mail, send_mail],
        model=scripted_model([AIMessage(content="", tool_calls=[_unknown_call()]), next_call]),
    )
    result = await graph.ainvoke({"messages": [HumanMessage("skip it")]}, {"configurable": {"thread_id": "t1"}})

    assert "__interrupt__" not in result
    answers = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(answers) == 1
    assert answers[0].tool_call_id == "u1"
    assert answers[0].status == "error"
    assert answers[0].content == NO_SUCH_TOOL
    assert any(isinstance(m, ToolMessage) and m.content == NO_SUCH_TOOL for m in seen_by_next_call)


@pytest.mark.asyncio
async def test_with_a_write_action_the_approval_covers_only_the_write_action(scripted_model):
    graph = build_graph(
        checkpointer=InMemorySaver(),
        tools=[list_mail, send_mail],
        model=scripted_model([
            AIMessage(content="", tool_calls=[_unknown_call(), {"id": "w1", "name": "send_mail", "args": {}}]),
            AIMessage(content="done"),
        ]),
    )
    config = {"configurable": {"thread_id": "t2"}}
    first = await graph.ainvoke({"messages": [HumanMessage("go")]}, config)

    approval = first["__interrupt__"][0].value
    assert approval["tool_call_ids"] == ["w1"]
    assert "get_mail_placeholder_skip" not in approval["actions"]

    result = await graph.ainvoke(Command(resume="approve"), config)
    by_id = {m.tool_call_id: m for m in result["messages"] if isinstance(m, ToolMessage)}
    assert by_id["u1"].content == NO_SUCH_TOOL
    assert by_id["w1"].content == "sent"


@pytest.mark.asyncio
async def test_with_a_read_the_read_runs_and_no_approval_is_asked(scripted_model):
    graph = build_graph(
        checkpointer=InMemorySaver(),
        tools=[list_mail, send_mail],
        model=scripted_model([
            AIMessage(content="", tool_calls=[_unknown_call(), {"id": "r1", "name": "list_mail", "args": {}}]),
            AIMessage(content="done"),
        ]),
    )
    result = await graph.ainvoke({"messages": [HumanMessage("go")]}, {"configurable": {"thread_id": "t3"}})

    assert "__interrupt__" not in result
    by_id = {m.tool_call_id: m for m in result["messages"] if isinstance(m, ToolMessage)}
    assert by_id["u1"].content == NO_SUCH_TOOL
    assert by_id["r1"].content == "two messages"


@pytest.mark.asyncio
async def test_the_tools_stage_never_gets_the_made_up_call(scripted_model):
    """LangGraph's tools stage would answer it "... is not a valid tool": only our answer is there."""
    graph = build_graph(
        checkpointer=InMemorySaver(),
        tools=[list_mail, send_mail],
        model=scripted_model([
            AIMessage(content="", tool_calls=[_unknown_call(), {"id": "w1", "name": "send_mail", "args": {}}]),
            AIMessage(content="done"),
        ]),
    )
    config = {"configurable": {"thread_id": "t4"}}
    await graph.ainvoke({"messages": [HumanMessage("go")]}, config)
    result = await graph.ainvoke(Command(resume="approve"), config)

    answers = [m for m in result["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "u1"]
    assert [m.content for m in answers] == [NO_SUCH_TOOL]
    assert not any("not a valid tool" in str(m.content) for m in result["messages"])


@pytest.mark.asyncio
async def test_a_bound_tool_that_is_not_classified_still_needs_approval(scripted_model):
    @tool("archive_mail")
    async def archive_mail() -> str:
        """Archives mail."""
        return "archived"

    graph = build_graph(
        checkpointer=InMemorySaver(),
        tools=[list_mail, archive_mail],
        model=scripted_model([AIMessage(content="", tool_calls=[{"id": "a1", "name": "archive_mail", "args": {}}])]),
    )
    result = await graph.ainvoke({"messages": [HumanMessage("archive")]}, {"configurable": {"thread_id": "t5"}})

    assert result["__interrupt__"][0].value["tool_call_ids"] == ["a1"]
