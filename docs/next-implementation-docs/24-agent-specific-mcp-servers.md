# Phase 24: Agent-specific MCP exposure

> Status: **Proposed** · Depends on: existing Phase 04 (auth/tenancy), Phase 09 (agent runtime), Phase 14 (approvals/audit), Phase 17 (security) and Phase 20 (context isolation) · Priority: **Medium**

## 1. Goal

Expose each Opsdesk digital worker to external MCP-capable applications so an authorized external AI assistant can discover and interact with that specific agent.

Example: a company has an Accounts Agent and a Sales Agent. The founder connects the Accounts Agent to an MCP-compatible AI client. That client can ask the Accounts Agent to perform approved accounts tasks and retrieve task status, without receiving broad access to every company connector.

## 2. Important distinction: MCP in two directions

The existing Phase 09 mentions MCP as a way for Opsdesk agents to access external tools. That is **inbound tool connectivity**: our agent runtime is an MCP client connecting to another MCP server.

This phase is the reverse: **outbound agent exposure**. Opsdesk acts as an MCP server so other AI clients can invoke one of our agents.

Do not mix these permission models or assume that an agent exposing itself through MCP should automatically receive access to all external MCP tools.

## 3. Recommended architecture

Use one shared, horizontally scalable **MCP Gateway** with a logical MCP identity/endpoint per agent. Do not deploy one process/container per agent in the first release.

```text
External MCP client (approved AI application)
        |
        | MCP over supported HTTP transport + OAuth authorization
        v
Opsdesk MCP Gateway
  ├─ authenticate client and token audience
  ├─ resolve company + agent identity
  ├─ check agent enabled state and granted scopes
  ├─ expose only this agent's approved tool schemas
  └─ rate-limit and write audit events
        |
        v
Agent Capability Adapter
        |
        v
Existing Task API → Temporal workflow → LangGraph Agent Runtime
        |
        v
Agent's permitted connectors + approval engine
```

Logical endpoint example:

`https://api.example.com/mcp/agents/{opaque-agent-id}`

The agent ID must be opaque and must not be treated as an authorization secret. Authentication and scopes are mandatory.

## 4. MCP tool design

Start with a small stable tool surface:

- `get_agent_profile`: name, purpose, supported capabilities and current availability; no secret configuration.
- `start_agent_task`: submit a typed task request within this agent's approved scope; returns a task ID and status.
- `get_agent_task`: retrieve status/output for a task the caller is authorized to access.
- `list_agent_tasks`: list only tasks visible to the connected client and agent scope.
- `request_agent_clarification`: create a clarification request for the company's authorized user, where supported.

Avoid exposing raw connector tools (e.g. unrestricted `send_email`, `post_payment`, `query_any_database`) directly through MCP. The agent's existing workflow and tool registry should govern the actual work. Any side effect still passes through server-side permissions and the Phase 14 approval policy.

For long-running jobs, `start_agent_task` should return promptly with a task ID. The external client can poll or use supported notifications for progress. Do not keep an MCP request open for a multi-hour workflow.

## 5. Per-agent identity and access model

An MCP connection is authorized for a specific:

- Company/tenant.
- Agent ID and immutable agent version or permitted version policy.
- External client/application identity.
- Scope set (e.g. `agent:profile:read`, `agent:task:create`, `agent:task:read`).
- Optional task, department or data boundary.
- Expiry, revocation state and rate limits.

An external client must not be able to change its company or agent ID by editing request parameters. Resolve the tenant and allowed agent from the validated credential and stored grant.

Use an OAuth-based authorization flow compatible with the selected MCP transport/client ecosystem. Validate issuer, audience, expiry, scopes and resource binding. Keep client secrets and provider tokens server-side; support revocation and credential rotation.

## 6. Configuration UI

Add an **MCP Access** panel to each agent's settings:

- Enable/disable external MCP access.
- Show the agent's MCP endpoint and supported capabilities.
- Create/revoke client grants.
- Select scopes and expiry.
- Show connected client identity and last-used time.
- View invocation history and errors.
- Rotate credentials/revoke all clients.

Only authorized company admins can enable or grant access. Users should understand which tools are visible to the external AI client before approving the connection.

## 7. Data model additions

Inspect existing agent/integration credential tables first. Add only missing entities:

- `agent_mcp_publications`: company_id, agent_id, enabled, endpoint_key, published_agent_version, created_by, updated_at.
- `mcp_client_grants`: company_id, agent_id, client_name, client_id, scopes, expires_at, revoked_at, created_by.
- `mcp_invocations`: company_id, agent_id, grant_id, tool_name, task_id, request_hash, outcome, latency_ms, created_at.

Never store long-lived plaintext secrets. Store credential hashes or encrypted credentials as appropriate for the selected auth mechanism.

## 8. Security requirements

- Enforce tenant RLS and agent-level authorization on every request.
- MCP server tool descriptions and arguments are untrusted input; validate every argument with strict schemas.
- Tool discovery must return only capabilities authorized by the current grant. Keep ordering deterministic when the available set is unchanged.
- Show users which tools an external model can invoke and when a tool is called.
- Require human approval for sensitive operations; the MCP client cannot bypass the approval engine.
- Protect against prompt injection in external client arguments and resources.
- Apply per-company, per-agent and per-client rate limits, request-size limits and audit logging.
- Do not return sensitive agent prompts, internal reasoning, hidden company memory or unrelated customer data.
- Use the official MCP specification and SDK version selected at implementation time; do not invent a custom protocol.

The MCP specification places emphasis on user consent, clear tool exposure and human control for tool invocation. See https://modelcontextprotocol.io/specification/latest and https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/SECURITY.md.

## 9. Implementation steps

1. Decide the supported MCP transport and auth flow based on the external clients to support first.
2. Implement the shared MCP gateway and tenant/agent resolver.
3. Implement the minimal read and task-submission tools.
4. Route `start_agent_task` through existing task creation and Temporal, not a separate runtime.
5. Add per-agent publication settings and client grants.
6. Add scoped audit records, rate limiting, revocation and credential rotation.
7. Validate integration with an MCP inspector and at least two external MCP clients.
8. Add additional agent capabilities only after permission and approval tests pass.

## 10. Testing and definition of done

- An MCP client connected to Agent A cannot discover or invoke Agent B tools.
- Company A grants cannot access Company B agents or tasks.
- Revoked/expired grants fail immediately according to token/session policy.
- Unauthorized write actions are rejected by the backend even if the client manually constructs a tool call.
- Long-running task creation returns a task ID and is observable in Opsdesk.
- Tool list is stable and scoped to authorized access.
- All MCP calls are auditable and rate limited.
