# 01: A Follow-up at an Approval drops it without another step, and is what the agent answers

**Type:** task

**Blocked by:** None (can start immediately)

**Status:** resolved

## Problem (owner's report, 2026-12-02)

Web interface, real data, thread `507058fa-81ca-4e1d-94c0-f16b6b161214` (`checkpoints/hitl.db`, around 09:36 UTC). The agent showed an Approval for a tool the owner didn't recognise. The owner neither approved nor rejected; they typed "Show me the tool description that you got for "get mail placeholder skip", and after that I will approve it."

What the thread holds:
- msg 6: the agent proposes `get_mail_placeholder_skip` (a made-up name, see 02); Approval shown.
- msg 7: rejected with `MOVED_ON_REJECTION` by `_turn_steps` (`src/agent/conversation.py`), which resumes the graph with `reject_writes`.
- msgs 8–12: the agent carries on: two `ms365_get-mail-message` reads, then `ms365_create-draft-email`, which parks at a second Approval. The `while interrupted:` loop rejects it at once; no card ever reaches the owner (in the web, `Turns._run` drops the `__interrupt__` chunk while `abandoning`).
- msg 13: "The approval request was declined…"
- msg 14: only now the owner's Follow-up.

This is the designed behaviour ("Acknowledging the rejection may park at another Approval: that one is abandoned too"), not a race. The rule changes.

## Decisions (grilling, 2026-12-02)

1. **Stop at the Approval.** A Follow-up sent while an Approval waits ends the earlier turn right there: the agent takes no step in it. The Follow-up is the next thing the model sees, together with the answers below, so nothing is rejected that the owner never saw.
2. **Nothing from the parked batch runs.** Every unanswered call on the latest tool batch is answered at once, written into the thread (as `close_interrupted_turn` does, `as_node="human_review"`), without running the tool node:
   - calls the Approval covers: not approved;
   - reads proposed alongside them: not run.
3. **Wording that points at the Follow-up**, both `status="error"`:
   - Approval calls: "Not approved: the owner answered with the message that follows instead. Respond to that message. Propose this action again only if that message asks for it."
   - Reads beside them: "Not run: the owner sent the message that follows before this ran. Respond to that message."
   - `OWNER_REJECTED` (an explicit Reject) is unchanged.
4. A Follow-up at the CLI is still more than one word (`_prompt_decision`); unchanged.

`GLOSSARY.md` (**Approval**) already states the rule. No ADR: easily reversed.

## What to build

- `_turn_steps` (shared by the CLI's `run_conversation` and the web's `stream_conversation`): with a pending Approval and a user message, write the answers above instead of streaming `reject_writes` through the graph; then the Follow-up's turn input as today. The `reject_writes` resume kind and `MOVED_ON_REJECTION` go if nothing else uses them.
- `stream_conversation` still yields the written answers before `APPROVAL_ABANDONED` (e.g. as a `{"human_review": {"messages": [...]}}` chunk), so the web tab gets a `step_finished` for each dropped call with its new result.
- `Turns._run`: the `abandoning` filter of `__interrupt__` chunks is no longer reachable; remove it. Keep the event order documented at the top of `turns.py` (`approval_decided`, the dropped calls' `step_finished`, then `turn_started`).
- CLI: the moved-on bookkeeping for `--debug` and the run log keeps working (`test_a_moved_on_approval_is_logged_as_rejected`, `test_debug_shows_a_moved_on_approval_turn_in_full`).

## Acceptance

- [x] Reproduction of the reported thread (driver level, scripted model): a turn parks at an Approval; a Follow-up is sent; the scripted model's next call receives the not-approved answer and the Follow-up as its last messages, and no model call happens between the Follow-up and that one. A second Approval proposed in answer to the Follow-up parks and is shown (not rejected).
- [x] A batch of a read plus a Write action, dropped by a Follow-up: the read never runs (its tool function is not called) and is answered "not run"; the Write action is answered "not approved".
- [x] Web: a Follow-up at an Approval publishes `approval_decided` (reject), a `step_finished` per dropped call with the new text, `turn_started`, then the Follow-up's answer; no answer from the earlier turn.
- [x] The thread never holds an unanswered tool call, also when a Stop or Ctrl-C lands during the Follow-up's turn.
- [x] Existing tests that encoded the old rule are updated: `tests/test_conversation_stream.py::test_a_follow_up_yields_the_abandonment_then_a_marker_then_its_own_turn`, `tests/test_approval_semantics.py` (moved-on text, scripted acknowledgement), `tests/web/test_web_approval.py` (`MOVED_ON_REJECTION`, `test_a_follow_up_while_an_approval_waits_rejects_it_and_is_answered_as_the_next_turn`, `test_stop_while_a_follow_up_abandons_the_approval_lands_where_a_reload_shows_it`), and the CLI session tests above.
- [x] `uv run pytest -m "not live and not browser"` passes; the browser journeys pass if any covers a Follow-up at an Approval.

## Comments

- 2026-12-02: Done on `fix/follow-up-at-approval` (f0a8aaa, review fixes 16308f6). `_drop_pending_approval` (`src/agent/conversation.py`) answers the parked batch as human_review (not approved / not run) and the Follow-up's turn follows; `reject_writes` and `MOVED_ON_REJECTION` are gone, the marker is `APPROVAL_DROPPED`, and ADR-010 has a 2026-12-02 amendment. Tests: `tests/test_approval_semantics.py` (reproduction; reads beside dropped unrun), `tests/test_conversation_stream.py` (stream order; no next step after the drop), `tests/web/test_web_approval.py` (event order; Stop in the Follow-up's turn), `tests/test_cli_ctrl_c.py` (Ctrl-C in the Follow-up's turn). `uv run pytest -m "not live and not browser"`: 849 passed; browser journeys: 4 passed. Known gap, not new: a Stop while the Follow-up's turn still waits on its login refresh (before the drop) leaves the Approval pending in the checkpoint although the tab saw `approval_decided`.
