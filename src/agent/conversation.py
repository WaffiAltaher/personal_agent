"""Shared entry point for starting and resuming agent conversations."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import date

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import Command

from agent.graph import answered_tool_call_ids, latest_ai_tool_batch, new_runtime_clock_iso
from agent.memory.run_log import NOT_APPROVED_FOR_FOLLOW_UP

# A Follow-up sent while an Approval waits: the answers to the parked batch's calls, which never run
# (NOT_APPROVED_FOR_FOLLOW_UP for the calls the Approval covers, this one for the reads beside them).
NOT_RUN_FOR_FOLLOW_UP = "Not run: the owner sent the message that follows before this ran. Respond to that message."

INTERRUPTED_BY_OWNER = (
    "Interrupted by the owner (Ctrl-C) before this finished; its outcome is unknown. "
    "Do not retry it unless the owner asks."
)

# stream_conversation's marker between dropping a pending Approval and the new turn.
APPROVAL_DROPPED = "__approval_dropped__"
_TURN_INPUT = "__turn_input__"

# Answers to open tool calls are written as this node: it routes by Command, so the update leaves no
# next step pending, and at an Approval (the node that parked) it answers the interrupt, so nothing
# of the earlier turn is left to run.
_HUMAN_REVIEW = "human_review"


class ConversationDriverError(ValueError):
    """Invalid resume or conversation input (refused, not crashed)."""


async def has_pending_approval(graph, config) -> bool:
    state = await graph.aget_state(config)
    return bool(state.interrupts)


async def _answer_open_calls(graph, config, state, content_for: Callable[[dict], str]) -> list[ToolMessage]:
    """Answer every unanswered call of the latest tool batch in ``state`` with ``content_for(call)``
    (``status="error"``), written as human_review. Returns the answers (nothing is written if none)."""
    messages = state.values.get("messages", [])
    last_ai = latest_ai_tool_batch(messages)
    answered = answered_tool_call_ids(messages)
    answers = [
        ToolMessage(content=content_for(tc), tool_call_id=tc["id"], name=tc["name"], status="error")
        for tc in (last_ai.tool_calls if last_ai is not None else [])
        if tc["id"] not in answered
    ]
    if answers:
        await graph.aupdate_state(config, {"messages": answers}, as_node=_HUMAN_REVIEW)
    return answers


async def _drop_pending_approval(graph, config) -> dict:
    """End a turn parked at an Approval without another step: every unanswered call on its tool
    batch is answered (not approved, or not run), and nothing in the batch runs. Returns the
    update written, as a node update ``{"human_review": {"messages": [...]}}``."""
    state = await graph.aget_state(config)
    covered = {i for interrupt in state.interrupts for i in interrupt.value.get("tool_call_ids", [])}
    # The calls the Approval covers are still unanswered, so there is always an answer to write.
    dropped = await _answer_open_calls(
        graph, config, state,
        lambda tc: NOT_APPROVED_FOR_FOLLOW_UP if tc["id"] in covered else NOT_RUN_FOR_FOLLOW_UP,
    )
    return {_HUMAN_REVIEW: {"messages": dropped}}


async def close_interrupted_turn(graph, config) -> None:
    """After a turn was cancelled mid-graph, answer each open tool call "interrupted by the owner"
    so the thread never holds an unanswered tool call. A pending Approval is left as it is:
    the next user message drops it (run_conversation and stream_conversation). Safe to run again:
    calls already answered are left alone, so it also runs before each new user message, in case
    an earlier run of it was itself interrupted before its write."""
    state = await graph.aget_state(config)
    if state.interrupts:
        return
    await _answer_open_calls(graph, config, state, lambda tc: INTERRUPTED_BY_OWNER)


async def _turn_steps(
    graph,
    config,
    *,
    user_message: str | None,
    resume_decision: str | None,
    today: date | None,
) -> AsyncIterator[dict]:
    """Apply the turn rules (refusals, closing a cancelled turn, dropping a pending Approval):
    yields the update that drops a pending Approval, then ``{_TURN_INPUT: input}``, the graph
    input that runs the turn."""
    if (user_message is None) == (resume_decision is None):
        raise ConversationDriverError("Pass exactly one of user_message or resume_decision.")

    pending = await has_pending_approval(graph, config)

    if resume_decision is not None:
        if not str(resume_decision).strip():
            raise ConversationDriverError("Resume requires a decision; an empty decision is refused.")
        if not pending:
            raise ConversationDriverError(
                "This conversation has no pending approval; resume is refused."
            )
        yield {_TURN_INPUT: Command(resume=resume_decision)}
        return

    assert user_message is not None
    await close_interrupted_turn(graph, config)
    # The Follow-up is what the agent answers next: the earlier turn takes no step after its Approval.
    if pending:
        yield await _drop_pending_approval(graph, config)
    yield {_TURN_INPUT: {
        "messages": [HumanMessage(content=user_message)],
        "model_call_count": 0,
        "runtime_clock_iso": new_runtime_clock_iso(today),
        "last_model_input_tokens": None,
        "message_count_at_last_model_call": 0,
        "stubbed_tool_call_ids": [],
    }}


async def run_conversation(
    graph,
    config,
    *,
    tools: list[BaseTool],
    user_message: str | None = None,
    resume_decision: str | None = None,
    today: date | None = None,
) -> dict:
    """Start or continue a conversation. Exactly one of user_message or resume_decision."""
    async for step in _turn_steps(graph, config, user_message=user_message, resume_decision=resume_decision,
                                  today=today):
        turn = step.get(_TURN_INPUT)
    return await graph.ainvoke(turn, config=config)


async def stream_conversation(
    graph,
    config,
    *,
    tools: list[BaseTool],
    user_message: str | None = None,
    resume_decision: str | None = None,
    today: date | None = None,
) -> AsyncIterator[dict]:
    """run_conversation's streaming form, under the same rules: yields each node's update as it
    happens (``{node: update}``, or ``{"__interrupt__": (Interrupt, ...)}`` when the turn parks at
    an Approval). The turn's final state is the thread's, as after run_conversation.

    A user message sent while an Approval waits first drops it: the answers to the parked calls come
    first, as ``{"human_review": {"messages": [...]}}`` (they belong to the earlier turn), then
    ``{APPROVAL_DROPPED: True}``, then the new turn's updates."""
    dropped = False
    async for step in _turn_steps(graph, config, user_message=user_message, resume_decision=resume_decision,
                                  today=today):
        if _TURN_INPUT in step:
            turn = step[_TURN_INPUT]
        else:
            dropped = True
            yield step
    if dropped:
        yield {APPROVAL_DROPPED: True}
    async for chunk in graph.astream(turn, config=config, stream_mode="updates"):
        yield chunk
