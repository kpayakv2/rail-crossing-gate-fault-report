# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

Layout: **single-context**. One glossary at the repo root, decisions in `docs/adr/`.

## Before exploring, read these

- **`CONTEXT.md`** at the repo root: the glossary (in Thai). Its "คำ" column is the only vocabulary to use; the "ไม่ใช้คำว่า" column lists words to avoid.
- **`docs/adr/`**: read ADRs that touch the area you're about to work in.
- This repo also keeps its source of truth outside the usual places (see `CLAUDE.md`): `docs/requirements.md` for requirements and `docs/plan.md` for status, decisions and open work. Read them when the task touches requirements or decisions.

If any of these files don't exist, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them lazily when terms or decisions actually get resolved.

## File structure

```
/
├── CONTEXT.md
├── docs/
│   ├── adr/
│   │   └── 0001-<decision>.md
│   ├── requirements.md
│   └── plan.md
├── design/
├── data/
└── tools/
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `CONTEXT.md`. Don't drift to synonyms the glossary explicitly avoids (e.g. "เหตุขัดข้อง", not "รายการชำรุด"; "สาเหตุ", not "เหตุ").

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0007 (event-sourced orders), but worth reopening because…_
