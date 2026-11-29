<!--
Title: Conventional Commit format, `type(scope): subject`, subject starts lowercase.
Enforced by .github/workflows/pr-title.yml. Examples in CONTRIBUTING.md.
-->

## Summary

Describe what this change does in one to three sentences. Fill in the issue this PR closes, or delete the line if there is none.

Closes #

## Why

Explain the user problem, constraint, or trade-off. Skip if the summary already covers it.

## Checklist

Tick what applies to this change:

- [ ] API surface changed: ran `make gen-api-types` and updated [`docs/api.md`](https://github.com/vidithq/vidit/blob/main/docs/api.md) if routes, contracts, or architecture decisions changed
- [ ] Schema or model changed: updated [`docs/data-model.md`](https://github.com/vidithq/vidit/blob/main/docs/data-model.md) if tables, invariants, or relationships changed
- [ ] Build, CI, env vars, or dev workflow changed: updated [`docs/engineering.md`](https://github.com/vidithq/vidit/blob/main/docs/engineering.md) (and [`README.md`](https://github.com/vidithq/vidit/blob/main/README.md) if local setup changed)
- [ ] Shared UI primitive or palette constant changed: updated [`docs/design.md`](https://github.com/vidithq/vidit/blob/main/docs/design.md) if design decisions changed

## Test plan

Describe how you verified this change, including the commands you ran and any browser flows you checked.

- [ ] Ran the local CI checks in [`CONTRIBUTING.md`](https://github.com/vidithq/vidit/blob/main/CONTRIBUTING.md#pull-request-flow)
- [ ] Verified the affected user flow manually

## Notes for the reviewer

Optional: known unknowns, follow-ups left out of this PR, or edge cases considered.
