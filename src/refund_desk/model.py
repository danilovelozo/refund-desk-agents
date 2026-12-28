"""The model behind an agent: the Claude API, or a script for tests and the demo."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

DEFAULT_MODEL = "claude-sonnet-5-6"


class ModelUnavailable(Exception):
    """The API could not answer. The run keeps its last saved state (AC-18)."""


class NoCredentials(Exception):
    """There is no API key or login, or the API refused it."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: Any


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


@dataclass(frozen=True)
class Turn:
    stop_reason: str
    content: Any
    """The assistant message as the API returned it. It goes back unchanged on the next call."""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    model: str = "scripted"


class Model(Protocol):
    def complete(self, *, role: str, system: str, messages: list[dict], tools: list[dict]) -> Turn:
        """One model call. `role` is the agent's name, used for logs and scripts."""
        ...


class ClaudeModel:
    """Calls the Messages API. The SDK already retries rate limits and network errors."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self.model = model
        self.effort = effort
        self.client = anthropic.Anthropic()

    def complete(self, *, role: str, system: str, messages: list[dict], tools: list[dict]) -> Turn:
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=16_000,
                system=system,
                messages=messages,
                tools=tools,
                output_config={"effort": self.effort},
                cache_control={"type": "ephemeral"},
            )
        except (
            anthropic.APIConnectionError,
            anthropic.RateLimitError,
            anthropic.InternalServerError,
        ) as error:
            raise ModelUnavailable(str(error)) from error
        except anthropic.AuthenticationError as error:
            raise NoCredentials(str(error)) from error
        except TypeError as error:
            # What the SDK raises when it finds no credentials at all.
            if "authentication" not in str(error):
                raise
            raise NoCredentials("no API key or login found") from error
        usage = response.usage
        return Turn(
            stop_reason=response.stop_reason or "unknown",
            content=response.content,
            tool_calls=[
                ToolCall(block.id, block.name, block.input)
                for block in response.content
                if block.type == "tool_use"
            ],
            usage=Usage(
                usage.input_tokens,
                usage.output_tokens,
                usage.cache_read_input_tokens or 0,
                usage.cache_creation_input_tokens or 0,
            ),
            model=response.model,
        )


class ScriptedModel:
    """Plays back turns written by hand. It is not a language model and proves nothing about one.

    `script` maps an agent's name to its turns. A turn is a list of `(tool, arguments)` calls,
    or a ready `Turn` when a test needs a special stop reason.
    """

    def __init__(self, script: dict[str, Iterable[list[tuple[str, dict]] | Turn]]) -> None:
        self.script = {role: iter(turns) for role, turns in script.items()}
        self.seen: list[dict] = []
        self._calls = 0

    def complete(self, *, role: str, system: str, messages: list[dict], tools: list[dict]) -> Turn:
        self.seen.append(
            {"role": role, "system": system, "messages": list(messages), "tools": tools}
        )
        turn = next(self.script[role])
        if isinstance(turn, Turn):
            return turn
        calls = []
        for name, arguments in turn:
            self._calls += 1
            calls.append(ToolCall(f"call_{self._calls}", name, arguments))
        content = [
            {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments} for c in calls
        ]
        return Turn("tool_use", content, calls)
