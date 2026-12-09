lazy from abc import ABC, abstractmethod
lazy from collections.abc import Callable
lazy from dataclasses import dataclass
lazy from enum import StrEnum

lazy from pydantic import BaseModel, ConfigDict, Field, ValidationError

lazy from meme_scanner.guard.processes import ProcessTable
lazy from meme_scanner.registry import Discoverable
lazy from meme_scanner.settings import Settings

BASH_TOOL = "Bash"


class HookName(StrEnum):
    PLAN = "plan"
    GATE = "gate"
    CHECKLIST = "checklist"


class HookEvent(StrEnum):
    STOP = "Stop"
    PRE_TOOL_USE = "PreToolUse"
    USER_PROMPT_SUBMIT = "UserPromptSubmit"


class PermissionDecision(StrEnum):
    DENY = "deny"


class StopDecision(StrEnum):
    BLOCK = "block"


class HookPayloadError(Exception):
    def __init__(self, error: ValidationError) -> None:
        super().__init__(f"hook input is not the JSON Claude Code sends: {error}")


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class ToolInput(_Schema):
    command: str = ""


class HookPayload(_Schema):
    event: HookEvent = Field(alias="hook_event_name")
    tool_name: str = ""
    tool_input: ToolInput = Field(default_factory=ToolInput)

    @classmethod
    def parse(cls, text: str) -> HookPayload:
        try:
            return cls.model_validate_json(text)
        except ValidationError as error:
            raise HookPayloadError(error) from error

    @property
    def shell_command(self) -> str | None:
        return self.tool_input.command if self.tool_name == BASH_TOOL else None


class HookSpecificOutput(_Schema):
    event: HookEvent = Field(serialization_alias="hookEventName")
    permission_decision: PermissionDecision | None = Field(
        default=None, serialization_alias="permissionDecision"
    )
    permission_decision_reason: str | None = Field(
        default=None, serialization_alias="permissionDecisionReason"
    )
    additional_context: str | None = Field(default=None, serialization_alias="additionalContext")


class HookReply(_Schema):
    decision: StopDecision | None = None
    reason: str | None = None
    system_message: str | None = Field(default=None, serialization_alias="systemMessage")
    hook_specific_output: HookSpecificOutput | None = Field(
        default=None, serialization_alias="hookSpecificOutput"
    )

    @classmethod
    def block(cls, reason: str, *, warning: str | None = None) -> HookReply:
        return cls(decision=StopDecision.BLOCK, reason=reason, system_message=warning)

    @classmethod
    def warning(cls, message: str) -> HookReply:
        return cls(system_message=message)

    @classmethod
    def deny(cls, reason: str) -> HookReply:
        output = HookSpecificOutput(
            event=HookEvent.PRE_TOOL_USE,
            permission_decision=PermissionDecision.DENY,
            permission_decision_reason=reason,
        )
        return cls(hook_specific_output=output)

    @classmethod
    def context(cls, event: HookEvent, text: str) -> HookReply:
        return cls(hook_specific_output=HookSpecificOutput(event=event, additional_context=text))

    def to_json(self) -> str:
        return self.model_dump_json(by_alias=True, exclude_none=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class GuardContext:
    settings: Settings
    processes: Callable[[], ProcessTable]


class GuardHook(ABC, Discoverable):
    def __init__(self, context: GuardContext) -> None:
        self._context = context

    @property
    @abstractmethod
    def name(self) -> HookName: ...

    @abstractmethod
    async def reply(self, payload: HookPayload) -> HookReply | None: ...
