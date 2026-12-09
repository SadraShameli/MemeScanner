lazy import json

lazy import pytest

lazy from meme_scanner.guard.hook import HookEvent, HookPayload, HookPayloadError, HookReply, StopDecision


def test_a_denial_is_written_in_the_shape_claude_code_reads() -> None:
    assert json.loads(HookReply.deny("no gate").to_json()) == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "no gate",
        }
    }


def test_a_block_and_a_warning_are_written_at_the_top_level() -> None:
    reply = HookReply(decision=StopDecision.BLOCK, reason="update the plan", system_message="unreadable")

    assert json.loads(reply.to_json()) == {
        "decision": "block",
        "reason": "update the plan",
        "systemMessage": "unreadable",
    }


def test_context_is_written_for_the_event_that_asked_for_it() -> None:
    assert json.loads(HookReply.context(HookEvent.USER_PROMPT_SUBMIT, "rules").to_json()) == {
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "rules"}
    }


def test_only_a_bash_call_carries_a_shell_command() -> None:
    bash = HookPayload.parse(
        json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}})
    )
    edit = HookPayload.parse(
        json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": "x"}})
    )

    assert bash.shell_command == "ls"
    assert edit.shell_command is None


def test_input_that_is_not_hook_json_is_rejected_with_a_typed_error() -> None:
    with pytest.raises(HookPayloadError, match="hook input"):
        HookPayload.parse("not json")
