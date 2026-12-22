---
name: pstack
description: Use pstack playbooks in Copilot Chat for rigorous engineering, verification, or when the user asks to use pstack.
---

# pstack bridge for Copilot Chat

This project skill bridges Copilot Chat to the user's existing pstack plugin. It does not copy or install the plugin. The plugin must be installed for the same user profile.

## Load pstack

1. Locate `pstack@cursor-plugins` in the user's plugin registry: `%USERPROFILE%\.claude\plugins\installed_plugins.json` on Windows or `$HOME/.claude/plugins/installed_plugins.json` elsewhere.
2. Read its `installPath` and confirm that `plugin.json` names `pstack` and that the `skills` directory exists.
3. For a general task, read `skills/poteto-mode/SKILL.md`, then only the playbook and leaf skills relevant to the task. Do not load the whole collection.
4. For verification-skill maintenance, read `skills/maintain-verification-skill/SKILL.md` and the project's `.claude/skills/verify-gate-web/SKILL.md` plus the relevant feature files.
5. If the registry entry or required files are missing, stop and tell the user pstack is not available in this profile. Do not download, install, or copy it automatically.

## Adapt to Copilot

- Treat pstack's Cursor-specific tool names and model slugs as source instructions, not available Copilot capabilities.
- Map `AskQuestion` to `ask_user`, `Grep` to `rg`, `Glob` to `glob`, and file reads to `view`.
- Use `task` only when the current instructions permit delegation. Do not delegate a simple lookup, a continuous trace, or an audit whose evidence fits direct reads.
- Use session todos only when they help track a multi-step task. Do not create planning files in the repository unless requested.
- If a pstack step requires a tool, model, marketplace feature, or integration unavailable in this Copilot session, state that limitation and continue only when the remaining steps are safe and useful. Never claim the skipped step ran.

## Project boundaries

- Follow `AGENTS.md`, `.github/copilot-instructions.md`, `CLAUDE.md`, and the applicable domain documents. Higher-priority instructions and repository safety rules take precedence over pstack.
- For n8n work, follow `docs/adr/0001-n8n-agent-access-rules.md`; do not use pstack as a reason to bypass its access limits or approval gates.
- Preserve unrelated worktree changes. Do not alter plugin configuration, credentials, or MCP configuration through this bridge.
- Verify the requested behavior with the repository's existing tests or disposable verification workflow before reporting success.
