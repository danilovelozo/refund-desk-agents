"""The agent loop: call the model, run the tools it asks for, repeat until it submits.

An agent finishes in one way only: by calling its `submit` tool with an object that passes
validation and the check the caller supplied. Everything else ends in `AgentStopped`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from .model import Model, ModelUnavailable, ToolCall
from .shop import ServiceUnavailable
from .tools import Tool
from .types import Evidence

Log = Callable[[str, dict], None]


class AgentStopped(Exception):
    """The agent did not reach a valid submission. The case goes to a person."""


class BadCall:
    """A call that could not run. The model is told why. It never becomes evidence, because the
    model wrote all of it (AC-10)."""

    ok = False

    def __init__(self, error: str | list[str]) -> None:
        self.result = {"error": error}


@dataclass(frozen=True)
class Limits:
    max_steps: int = 12
    max_tokens: int = 120_000
    max_rejected_submissions: int = 3


@dataclass
class Agent:
    role: str
    instructions: str
    output: type[BaseModel]
    tools: list[Tool] = field(default_factory=list)
    check: Callable[[Any, list[Evidence]], list[str]] = lambda output, evidence: []
    limits: Limits = field(default_factory=Limits)

    def run(self, model: Model, task: dict, log: Log) -> tuple[Any, list[Evidence]]:
        """Return the accepted submission and every tool result seen on the way."""
        submit = {
            "name": "submit",
            "description": "Hand in your final answer. Call it alone, once you are done.",
            "input_schema": self.output.model_json_schema(),
        }
        definitions = [tool.definition() for tool in self.tools] + [submit]
        messages: list[dict] = [{"role": "user", "content": json.dumps(task, ensure_ascii=False)}]
        evidence: list[Evidence] = []
        answered: set[str] = set()
        tokens = rejected = 0
        reminded = False

        for step in range(1, self.limits.max_steps + 1):
            try:
                turn = model.complete(
                    role=self.role, system=self.instructions, messages=messages, tools=definitions
                )
            except ModelUnavailable as error:
                log("model_unavailable", {"agent": self.role, "step": step, "error": str(error)})
                raise
            tokens += turn.usage.total
            log(
                "model_call",
                {
                    "agent": self.role,
                    "step": step,
                    "model": turn.model,
                    "stop_reason": turn.stop_reason,
                    "usage": vars(turn.usage),
                },
            )
            if turn.content:  # the API refuses an empty assistant message
                messages.append({"role": "assistant", "content": turn.content})

            if turn.stop_reason == "end_turn" and not reminded:
                reminded = True
                messages.append({"role": "user", "content": "Call `submit` with your answer."})
                continue
            if turn.stop_reason != "tool_use":
                # Cut short, refused or malformed: its tool calls may be incomplete (AC-17).
                raise AgentStopped(f"{self.role} stopped with '{turn.stop_reason}'")

            results = []
            for call in turn.tool_calls:
                if call.name == "submit":
                    accepted, problems = self._judge(call, len(turn.tool_calls), evidence)
                    log(
                        "submission",
                        {"agent": self.role, "output": call.arguments, "problems": problems},
                    )
                    if accepted is not None:
                        return accepted, evidence
                    rejected += 1
                    results.append(_result(call, {"problems": problems}, ok=False))
                    continue
                item = self._look_up(call, answered)
                heard = {"tool": call.name, "arguments": call.arguments, "ok": item.ok}
                log("tool_call", {"agent": self.role, **heard, "result": item.result})
                if isinstance(item, Evidence):
                    evidence.append(item)
                results.append(_result(call, item.result, item.ok))
            messages.append({"role": "user", "content": results})

            if rejected >= self.limits.max_rejected_submissions:
                raise AgentStopped(f"{self.role} had {rejected} submissions rejected")
            if tokens >= self.limits.max_tokens:
                raise AgentStopped(f"{self.role} used its token budget")
        raise AgentStopped(f"{self.role} reached its limit of {self.limits.max_steps} steps")

    def _judge(
        self, call: ToolCall, calls_in_turn: int, evidence: list[Evidence]
    ) -> tuple[Any, list[str]]:
        if calls_in_turn > 1:
            return None, ["call submit alone, after reading the results of the other tools"]
        try:
            output = self.output.model_validate(call.arguments)
        except ValidationError as error:
            return None, _readable(error)
        problems = self.check(output, evidence)
        return (None if problems else output), problems

    def _look_up(self, call: ToolCall, answered: set[str]) -> Evidence | BadCall:
        tool = next((tool for tool in self.tools if tool.name == call.name), None)
        if tool is None:
            return BadCall(f"there is no tool called '{call.name}'")
        try:
            arguments = tool.arguments.model_validate(call.arguments).model_dump()
        except ValidationError as error:
            return BadCall(_readable(error))
        key = f"{call.name}:{arguments}"
        if key in answered:
            return BadCall("you already have this answer, look at the earlier result")
        try:
            answer, ok = tool.run(**arguments), True
            answered.add(key)
        except ServiceUnavailable as error:
            answer, ok = {"error": f"{error}. You may try once more."}, False
        return Evidence(tool=tool.name, arguments=arguments, ok=ok, result=answer)


def _result(call: ToolCall, answer: dict, ok: bool) -> dict:
    return {
        "type": "tool_result",
        "tool_use_id": call.id,
        "content": json.dumps(answer, ensure_ascii=False),
        "is_error": not ok,
    }


def _readable(error: ValidationError) -> list[str]:
    return [f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}" for e in error.errors()]
