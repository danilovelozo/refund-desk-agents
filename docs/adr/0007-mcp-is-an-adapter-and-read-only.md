# 7. MCP is an adapter, and it is read-only

Date: 2026-12-28. Status: accepted.

## Context

The lookup tools are useful outside this project, for example to a support person working in
an MCP client. The agents here run in the same process as the tools.

## Decision

- The agents call the tools directly. Going through a protocol would add a process and a
  failure mode, with no gain.
- `mcp_server.py` exposes the same read-only tools over MCP. The customer is fixed when the
  server starts, and is not an argument the model can choose. The server reads the desk's
  database too, so it sees the refunds the desk has paid.
- Approving and paying are not exposed. An approval has to come from a person, and through
  MCP the server cannot tell who is calling the tool.
