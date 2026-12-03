# 02: A call to a tool that isn't bound gets "no such tool", not an Approval

**Type:** task

**Blocked by:** None (can start immediately)

**Status:** resolved

## Problem

In thread `507058fa-81ca-4e1d-94c0-f16b6b161214` (see 01) the model proposed `get_mail_placeholder_skip` with `{}` (msg 6). No tool by that name exists anywhere in `src/`: the model made it up. The thread ran on the `anthropic:` provider (`model_provider: anthropic`, `claude-sonnet-5-5`), whose native tool calling let the unknown name through; at msg 8 the model itself wrote "That last call was a mistake on my side".

- The `claude_code:` adapter already refuses such a call and re-asks once (`_check_call`, `src/agent/claude_code_model.py`). `anthropic:` and `google_genai:` have no such check.
- `pending_approval_tool_calls` (`src/agent/graph.py`) counts every name not on a read list as needing Approval; ADR-010 says so on purpose ("Write actions, unclassified tools, unknown tool names — goes through the approval gate"). So the owner was shown an Approval for a call that cannot run; approving it would only have returned LangGraph's "not a valid tool" error.

## Decisions (grilling, 2026-12-03)

1. **One check in the graph, for every provider.** In `human_review_node`, a call whose name is not a bound tool is answered at once, beside the pre-approval `check_failures`: it never gets an Approval and never reaches the tools node. The rest of its batch goes on as usual (Write actions still get an Approval, reads still run). The `claude_code:` re-ask stays. Fail closed is unchanged for bound tools: a bound but unclassified tool still needs Approval.
2. **Wording**, `status="error"`, no list of tool names: "No tool named '<name>' exists, so this call did not run. Use only the tools you were given."
3. **No extra counting:** no run log entry, no eval metric. The answer in the thread and the Langfuse trace is enough.

No glossary change: a call to a tool that doesn't exist is not a Write action and is not covered by an Approval.

## What to build

- `human_review_node` (`src/agent/graph.py`): answer calls whose name is not among the bound tools' names with the message above, before deciding what needs Approval; drop them from the calls needing Approval. Bound tool names come from the tools passed to `build_graph`, the same set `read_tool_names` and `checks` are built from. Code above `interrupt()` must stay side-effect free (the node re-runs on resume), so the answers are built the same way `check_failures` are.
- `docs/ARCHITECTURE_DECISIONS.md`, ADR-010: a dated amendment saying an unknown tool name is answered at once instead of gated, and why (it cannot run; an Approval for it only confuses the owner). Don't rewrite the earlier text.

## Acceptance

- [x] The reported case: a scripted model (not `claude_code:`) calls `get_mail_placeholder_skip` with `{}`: no interrupt, the call is answered with the wording above (`status="error"`), and the model's next call sees that answer.
- [x] A batch of an unknown name plus a Write action: the unknown name is answered at once; the Approval covers only the Write action (its `tool_call_ids` and `actions` don't include the unknown name).
- [x] A batch of an unknown name plus a read: the read runs, the unknown name is answered, no Approval.
- [x] A bound tool that isn't classified read still needs Approval (fail closed unchanged).
- [x] The tools node never receives a call with an unknown name.
- [x] ADR-010 amended.
- [x] `uv run pytest -m "not live and not browser"` passes.

## Comments

- 2026-12-03: Done on `fix/unknown-tool-name` (2d81d36, review fixes b05e9ee). `human_review_node` (`src/agent/graph.py`) answers calls whose name isn't bound with `build_no_such_tool_message` and writes them before anything else (it routes to itself), so no Approval ever covers them; `bound_tool_names` is required. Review found that answering them only after the owner's decision could fail open when the web server rebuilds the graph with more tools while an Approval waits; writing them first closes that and also keeps the no-such-tool answer when a Follow-up drops the Approval. ADR-010 amended 2026-12-03; `classification.py` docstring updated. Tests: `tests/test_unknown_tool_name.py` (reported case, with a Write action, with a read, fail closed unchanged, never reaches the tools node, rebuild while waiting, Follow-up drop, reject), `tests/test_write_action_classification.py` (renamed). `uv run pytest -m "not live and not browser"`: 857 passed; browser journeys: 4 passed.
