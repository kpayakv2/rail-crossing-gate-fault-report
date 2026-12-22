# Shared agent instructions

Use this file as the cross-agent baseline for the repository. It complements, rather than replaces, the domain sources:

- `CONTEXT.md` defines project vocabulary and facts.
- `CLAUDE.md` records project-specific working rules and design constraints.
- `docs/plan.md` records current status and decisions.
- `docs/requirements.md` is the source of truth for requirements.

Read the relevant sources before making domain decisions. When changing a design, update `docs/requirements.md` in the same change. Do not invent project facts or numbers; trace them to `data/source/` or ask the owner.

## Domain and data

- Use the terms in `CONTEXT.md`, including "เหตุขัดข้อง" and "สาเหตุ".
- Treat LINE reports as incoming information to read, compare, and have a person confirm; do not make the web app generate outgoing LINE reports.
- Select a gate from the registered list; do not ask users to type its kilometer marker.
- Do not guess missing organizational names or data. Use the wording specified in `CLAUDE.md`.
- Do not copy real LINE user or group identifiers, messages, or images into the repository, documentation, or GitHub.

## n8n access

Before any n8n work, follow `CLAUDE.md` and `docs/adr/0001-n8n-agent-access-rules.md` in full. Use the n8n MCP only; do not use its REST API, browser UI, files, or database. Keep searches and actions within the allowlisted Gate workflows, `line_gate_*` Data Tables, and permitted credentials.

Read-only inspection is allowed within that scope. Before any level-two action, present the exact plan and obtain the owner's confirmation. Level-three actions are prohibited. Never copy credentials into the repository.

## Agent tools and verification

- MCP servers, skills, and plugins are configured separately for each agent. Do not assume access because another agent has it, copy one agent's configuration into another, or add credentials to the repository.
- Follow `docs/agents/mcp-integration-plan.md` before proposing agent MCP changes. Obtain approval for each configuration change.
- Before verifying the web app, read `.claude/skills/verify-gate-web/SKILL.md`. Use its disposable-instance procedure; do not test against the live service or its data.
- Preserve unrelated worktree changes. Never revert or overwrite changes that are not part of the task.
