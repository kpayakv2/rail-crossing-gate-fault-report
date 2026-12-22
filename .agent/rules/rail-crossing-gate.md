Follow the repository-root `AGENTS.md` as the shared project baseline. Read `CONTEXT.md`, `CLAUDE.md`, and the relevant project documents before acting.

Use the vocabulary and data rules in those sources. For n8n, follow `docs/adr/0001-n8n-agent-access-rules.md`; do not access n8n through any route other than its MCP, and ask for approval before level-two actions. Before web verification, read `.claude/skills/verify-gate-web/SKILL.md` and use a disposable instance.

Do not assume another agent's MCP, skill, plugin, or credentials are available to this agent. Do not edit any agent MCP configuration without presenting the exact change and receiving approval.
