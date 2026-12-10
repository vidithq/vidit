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

- Issue types: Feature, Debt, Task, Bug, Epic.
- Every issue belongs to exactly one epic. Standing epics (never close): [Debt](https://github.com/vidithq/vidit/issues/636), [Bugs](https://github.com/vidithq/vidit/issues/637), and [Small features](https://github.com/vidithq/vidit/issues/832) for single-PR features. Create an outcome epic only when a feature spans multiple issues; open its body with the closing condition.
- Instance operations live outside this repository.

## Doc writing rules

1. **One fact, one home.** Link instead of restating.
2. **No tracker content in `docs/*.md` or code.** No `Status:`, version milestones (`v0.4`, `v0.5`), or release names.
3. **Google developer documentation style.** Present tense, active voice, imperative mood, plain words, no hedge prose, no filler intros, no marketing adjectives.
4. **Diagram first.** Open mechanism docs with a Mermaid diagram (rendered locally before commit with `npx -y @mermaid-js/mermaid-cli -i x.mmd -o x.png -b white --size 1500`), then explain one region at a time; [`docs/ingestion.md`](docs/ingestion.md) is the model.

## Conventions

- Code language: English (variables, functions, comments, commits).
- Backend layering (`core → models → schemas → services → routers`), `CodedError` rules, and shared fixtures live in [`docs/engineering.md#backend-layering`](docs/engineering.md#backend-layering) and [`backend/tests/conftest.py`](backend/tests/conftest.py). Pydantic schemas use `XxxCreate`, `XxxRead`, `XxxUpdate`, `XxxList`.
- **Front-end primitives:** Reuse the primitives in [`docs/design.md#primitives-by-job`](docs/design.md#primitives-by-job). Stop and ask the maintainer before creating a new reusable primitive or a bespoke UI element (excluding page layout wrappers and known-bespoke surfaces like `map/`, BlockNote, and `FileManager`). ESLint enforces layer and primitive gates ([`docs/engineering.md#frontend-layering-and-map-runtime`](docs/engineering.md#frontend-layering-and-map-runtime), [`docs/design.md#gates`](docs/design.md#gates)).
- **Single source of truth:** Grep before adding a helper, constant, or type. Run `make gen-api-types` instead of hand-writing API types. Update both sides of every mirror listed in [`docs/engineering.md#hand-kept-mirrors`](docs/engineering.md#hand-kept-mirrors) in the same PR.
- **Comments:** Default to none. Comment only non-obvious constraints, invariants, workarounds, or mirror pointers, plus one-line FastAPI route summaries for OpenAPI.

## UI work

- For a new surface or layout change, show 2 to 3 variants on the same preview and wait for the maintainer's pick.
- Start new views from the nearest existing surface; ask before diverging.
- Cut redundant labels, counts, and subtitles that restate visible UI.
- End a UI task with a running preview seeded with realistic data and clickable links for each affected surface.
