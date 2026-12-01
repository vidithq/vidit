# Vidit: project context for AI tools

Setup, PR flow, and conventions live in [`README.md`](README.md) and [`CONTRIBUTING.md`](CONTRIBUTING.md). Read both before working.

## Where things live

| Content | Home | Not allowed in |
|---|---|---|
| Vision (problem, persona, principles) | `README.md` | `docs/`, source code |
| Roadmap / work tracker / priorities | [Issues in `vidithq/vidit`](https://github.com/vidithq/vidit/issues), grouped under epics (see [Issues and epics](#issues-and-epics)) | `docs/`, source code |
| Reference architecture & decisions | `docs/*.md` | issues |
| REST endpoint specs | FastAPI OpenAPI `/docs` + `frontend/src/lib/api-types.ts` | hand-written prose in `docs/` |
| Release history | [GitHub Releases](https://github.com/vidithq/vidit/releases) | `docs/`, issues |
| Contribution flow + doc-sync rule | `CONTRIBUTING.md` | scattered |
| Local-dev setup | `README.md` | `docs/` |
| AI / agent rules (this file) | `AGENTS.md` | scattered |

Update `docs/*.md` when architecture, invariants, or decisions change; CI enforces OpenAPI type sync.

### Issues and epics

- Every issue has a type: Feature, Debt, Task, Bug or Epic.
- An epic is a parent issue for one finishable outcome, with the issues that deliver it as sub-issues. Its body opens with the condition that closes it.
- Every issue belongs to exactly one epic. An epic names one finishable outcome. Every Debt issue goes under the standing [Debt](https://github.com/vidithq/vidit/issues/636) epic, every Bug under the standing [Bugs](https://github.com/vidithq/vidit/issues/637) epic, and a feature that takes one issue and one pull request and belongs to no outcome epic under the standing [Small features](https://github.com/vidithq/vidit/issues/832) epic. These three epics never close. An epic that would hold a single issue is not created: a small feature goes under Small features, and a larger one is split into the issues that deliver it.
- A private maintainer board schedules the issues with three fields: Status, Version (the release it ships in, or Unscheduled) and Area (a category such as Moderation, Accounts, Ingestion or Map). Versions say when; epics say what.
- Operations of the vidit.app instance are tracked separately, outside this repo.

## Doc writing rules

1. **One fact, one home.** If it lives elsewhere, link; don't restate.
2. **No tracker content in reference docs or code.** No `(current)`, `Status:`, version milestones (`v0.4`, `v0.5`…), or their names (e.g. *Open beta*) in `docs/*.md` or source files. Roadmap tracking lives in the issues and contributor-facing meta (README, AGENTS, CONTRIBUTING, issue templates).
3. **No hedge prose in reference docs.** "We should consider…", "may want to…", "it's important to…": make it a decision or an issue.
4. **No "for context" / "for clarity" intros.** State the thing.
5. **Adjectives → consequences or delete.** "Critical" → "fails the deploy if missing". "Important" → delete. "Complex" → describe or drop.
6. **If a sentence can be deleted with no information loss, delete it.**
7. **Google developer documentation style in `docs/*.md`.** Second person, present tense, active voice, imperative mood for instructions, sentence-case headings, one idea per sentence. No aphorisms, idioms, metaphors, marketing adjectives, rhetorical questions, or exclamation marks.
8. **Diagram first.** A human-facing doc opens with a Mermaid diagram of the mechanism, function or module names in bold, one visual class per level of sharing or criticality, and a legend; the prose then explains one region of the diagram at a time, and a section that needs more detail gets another diagram in the same style rather than paragraphs. Reference tables stay tables (the grammar table, warning and refusal codes, disposition matrices), and every diagram renders locally before it is committed (`npx -y @mermaid-js/mermaid-cli -i x.mmd -o x.png -b white --size 1500`); [`ingestion.md`](docs/ingestion.md) is the model.

## Conventions

- Code language: English (variables, functions, comments, commit messages)
- Backend layering: `core → models → schemas → services → routers`, with the invariants and the `tests/test_architecture.py` checks in [`docs/engineering.md` → Backend layering](docs/engineering.md#backend-layering). Declare unique `(code, status_code)` pairs on `CodedError` subclasses, and define shared root test fixtures (`make_user`, `db`, `client`, `fresh_invite`, `live_limiter`) in [`tests/conftest.py`](backend/tests/conftest.py).
- Pydantic schemas: `XxxCreate`, `XxxRead`, `XxxUpdate`, `XxxList`
- **Front-end: compose from shared primitives, never hand-roll a one-off.** Every UI element reuses or thinly wraps the primitive that design.md's [Primitives by job](docs/design.md#primitives-by-job) table names for its job. A bespoke input, button or card defined inline in a page or feature component is a review-blocker, because that is how one widget drifts into incompatible versions, and so is a second primitive for a job the table already covers. Before writing styled markup that is itself a UI element (control, card, badge, pill, panel, input, section, tile) and does not reduce to existing primitives, **stop and ask the maintainer** whether you intend a new reusable primitive or a deliberate one-off; a new primitive gets a row in that table. Not gated: composing primitives into a page or layout (`PageShell` / `Card` plus flex or grid wrappers, spacing) and the known-bespoke surfaces (`map/` canvas, the BlockNote rich-text editor, `FileManager` internals, page scaffolding, image and asset routes). Swapping to an existing constant or adding a focus affordance to an existing wrapper needs no confirmation. ESLint enforces the layer DAG and the primitive gates: [`docs/engineering.md` → Frontend layering](docs/engineering.md#frontend-layering-and-map-runtime) and [`docs/design.md` → Gates](docs/design.md#gates).
- Single source of truth: before adding a helper, constant, or type, grep for an existing one, since a duplicated source of truth is what review rejects first. Validation homes, generated types and constants (`make gen-api-types`; never hand-write either), server-computed flags, and every hand-kept frontend mirror of backend behaviour are in [`docs/engineering.md` → Hand-kept mirrors](docs/engineering.md#hand-kept-mirrors): change both sides of a mirror in the same PR, and add a new mirror to that table. CI gates are listed in [`docs/engineering.md` → GitHub Actions](docs/engineering.md#github-actions).
- Code comments: default to none. A comment states only what the code cannot: a hidden constraint or invariant, a bug it prevents, a security or performance rationale, why a `# type: ignore` / `@ts-expect-error` exists, a non-obvious decision, or surprising external behaviour. Delete comments that restate the adjacent line, docstrings that echo the signature, and `Usage:` blocks for trivial symbols. Keep the first-line summary of a FastAPI route-handler docstring: it surfaces as the OpenAPI description. Keep one short pointer on each side of a hand-kept mirror ([`engineering.md#hand-kept-mirrors`](docs/engineering.md#hand-kept-mirrors)), for example `Mirrors backend storage.derivative_key; change both.`, and keep a comment to the fewest lines that hold the fact.

## UI work

- Before you build a new surface or change a layout, show two or three mockups or variants on the same preview and wait for the maintainer's pick. Small adjustments need no mockup.
- Start a new view, edit or submit surface from the nearest existing one. Ask before you diverge from it.
- Delete text the screen already shows: no title plus subtitle, no helper line, count or label that restates something visible. Every line on the default view justifies itself. Merge rows when that saves a line without losing information.
- End a UI task with a running preview and a list of clickable links, one per affected surface.
- Seed the preview with realistic data: real images and videos, long lists, approvals, the states a reader meets. Prefer real data over synthetic fixtures.
