"""Build episodic run records from a completed graph result."""

from __future__ import annotations

from datetime import date

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from agent.memory.episodic import RunRecord
from agent.chat_model import is_claude_code_model
from agent.pricing import cost_by_model_usd, cost_usd

# A Follow-up sent while an Approval waits: the answer to each call the Approval covers, which never
# runs (agent.conversation writes it). Here because the run log counts it as a rejection, and
# agent.conversation imports agent.graph, which imports this module.
NOT_APPROVED_FOR_FOLLOW_UP = (
    "Not approved: the owner answered with the message that follows instead. Respond to that message. "
    "Propose this action again only if that message asks for it."
)


def _final_output(messages: list[BaseMessage]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and not getattr(msg, "tool_calls", None):
            content = msg.content
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return " ".join(
                    block["text"]
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                )
    return ""


def _answers(messages: list[BaseMessage]) -> str:
    """Each turn's final answer, one per line: a Conversation's Follow-ups each start a turn."""
    turns: list[list[BaseMessage]] = [[]]
    for msg in messages:
        if isinstance(msg, HumanMessage) and turns[-1]:
            turns.append([])
        turns[-1].append(msg)
    return "\n".join(answer for turn in turns if (answer := _final_output(turn)))


def _tools_called(messages: list[BaseMessage]) -> list[str]:
    return [
        tc["name"]
        for msg in messages
        if isinstance(msg, AIMessage)
        for tc in getattr(msg, "tool_calls", [])
    ]


def _sum_usage_metadata(messages: list[BaseMessage]) -> tuple[dict | None, dict | None]:
    """Return (episodic token_usage dict, LangChain usage dict for pricing)."""
    prompt = completion = total = cached_input = 0
    priced: dict = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "input_token_details": {},
    }
    found = False
    for msg in messages:
        if not isinstance(msg, AIMessage):
            continue
        meta = getattr(msg, "usage_metadata", None)
        if not meta:
            continue
        found = True
        prompt += meta.get("input_tokens", 0)
        completion += meta.get("output_tokens", 0)
        total += meta.get("total_tokens", 0) or (
            meta.get("input_tokens", 0) + meta.get("output_tokens", 0)
        )
        priced["input_tokens"] += meta.get("input_tokens", 0)
        priced["output_tokens"] += meta.get("output_tokens", 0)
        priced["total_tokens"] += meta.get("total_tokens", 0) or (
            meta.get("input_tokens", 0) + meta.get("output_tokens", 0)
        )
        details = meta.get("input_token_details") or {}
        cached_input += details.get("cache_read") or 0
        merged = priced["input_token_details"]
        for key, value in details.items():
            merged[key] = merged.get(key, 0) + (value or 0)

    if not found:
        return None, None
    episodic_usage = {
        "prompt": prompt,
        "completion": completion,
        "total": total,
    }
    if cached_input:
        episodic_usage["cached_input"] = cached_input
    if not priced["input_token_details"]:
        priced.pop("input_token_details")
    return episodic_usage, priced


def _claude_code_cost(messages: list[BaseMessage], *, on: date) -> float | None:
    """A `claude_code:` run priced by the model the CLI reports it ran, never the alias or
    configured name (ADR-016); None if any call has no reported model or no price."""
    by_model: dict[str | None, list[BaseMessage]] = {}
    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "usage_metadata", None):
            by_model.setdefault(msg.response_metadata.get("model_name"), []).append(msg)
    if not by_model:
        return None
    return cost_by_model_usd({name: _sum_usage_metadata(msgs)[1] for name, msgs in by_model.items()}, on=on)


def _is_step_limit_answer(message: BaseMessage | None) -> bool:
    # Keep in sync with agent.graph.STEP_LIMIT_ANSWER (avoid importing graph here).
    step_limit_answer = (
        "Stopped: the agent hit its step limit without a final answer. "
        "Try a narrower question."
    )
    return (
        isinstance(message, AIMessage)
        and not getattr(message, "tool_calls", None)
        and message.content == step_limit_answer
    )


def _detect_outcome(messages: list[BaseMessage], *, error: str | None) -> str:
    if error:
        return "error"
    if messages and _is_step_limit_answer(messages[-1]):
        return "step limit"
    # A Follow-up at an Approval rejects it too.
    for msg in messages:
        if isinstance(msg, ToolMessage) and msg.status == "error":
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            if "rejected by the user" in content.lower() or content == NOT_APPROVED_FOR_FOLLOW_UP:
                return "rejected"
    return "completed"


def build_run_record(
    result: dict,
    user_input: str,
    *,
    model_name: str,
    run_date: date,
    error: str | None = None,
    thread_id: str | None = None,
) -> RunRecord:
    messages: list[BaseMessage] = result.get("messages", [])
    token_usage, priced_usage = _sum_usage_metadata(messages)
    if is_claude_code_model(model_name):
        run_cost = _claude_code_cost(messages, on=run_date)
    else:
        run_cost = (
            cost_usd(model_name, priced_usage, on=run_date) if priced_usage is not None else None
        )
    return RunRecord(
        user_input=user_input,
        final_output=_answers(messages),
        tools_called=_tools_called(messages),
        token_usage=token_usage,
        cost_usd=run_cost,
        outcome=_detect_outcome(messages, error=error),
        error_message=error,
        thread_id=thread_id,
    )
