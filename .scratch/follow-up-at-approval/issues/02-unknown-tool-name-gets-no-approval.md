# 02: A call to a tool that isn't bound gets "no such tool", not an Approval

**Type:** task

**Blocked by:** None (can start immediately)

**Status:** needs-triage

## Problem

In thread `507058fa-81ca-4e1d-94c0-f16b6b161214` (see 01) the model proposed `get_mail_placeholder_skip`. No tool by that name exists anywhere in `src/`: the model made it up. `pending_approval_tool_calls` (`src/agent/graph.py`) counts every name not on a read list as needing Approval (fail closed, ADR-010), so the owner was shown an Approval for a call that cannot run; approving it would only have returned LangGraph's "not a valid tool" error. The owner, not recognising the tool, asked for its description, which doesn't exist.

## Proposed

A call whose name is not a bound tool is answered at once (error `ToolMessage`, e.g. "No tool named `<name>`; use one of the tools you were given."), never shown as an Approval, like the argument checks that answer a call before Approval (`check_failures` in `human_review_node`). Fail closed stays: a bound but unclassified tool still needs Approval.

Not yet grilled: confirm the wording, whether the answer lists the bound tool names, and whether ADR-010 needs a note.

## Comments
