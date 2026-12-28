# 2. Python, with the agent loop written by hand

Date: 2026-12-28. Status: accepted.

## Context

The project has to show how an agent works, not which framework can hide it. It also needs
control over what happens between two model calls: budget, event log, refused calls, a
submission checked by code.

## Options

1. **LangGraph.** Gives state, checkpoints and human interrupts. For three agents in a fixed
   order, most of what it offers would be unused, and the reader would have to know it.
2. **The SDK's tool runner.** Removes the loop. The points where this project needs control
   are inside that loop.
3. **A loop of about a hundred lines over the Messages API.**

## Decision

Option 3, in Python: it is the usual language for this kind of work, and the runtime
dependencies are the model SDK, Pydantic and, for one optional adapter, the MCP SDK.

Tool arguments are validated in the client with Pydantic. A bad argument goes back to the
model as an error, the same path every other tool error takes.

## When to change it

Branches that run in parallel, long waits in the middle of an agent, or several flows sharing
the same nodes would justify a graph framework.
