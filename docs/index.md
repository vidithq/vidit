# Vidit documentation

Technical reference for Vidit, an open-source OSINT/GEOINT geolocation archive for armed-conflict events. Source code is published on [GitHub](https://github.com/vidithq/vidit) under AGPL-3.0.

## Reference

- [**API**](api.md): cross-cutting HTTP conventions, authentication, API token allowlist, error envelope, rate limits, and OSA exchange.
- [**Data model**](data-model.md): lifecycle diagram, ER diagram, cross-table invariants, and schema design decisions.
- [**Ingestion**](ingestion.md): tweet-to-event extraction contract, recognized signals, bot pipeline, and X archive import.
- [**Archival**](archival.md): archived snapshots of source links.
- [**Imagery**](imagery.md): supported satellite and aircraft imagery providers and source warnings.
- [**Conflicts**](conflicts.md): armed-conflict referential and daily sync.
- [**Engineering**](engineering.md): architecture layering, hand-kept mirrors, local environment, CI test suites, deployment roles, and runtime particularities.
- [**Design**](design.md): UI architecture, theme tokens, primitive catalog, and design decisions.
- [**Backups**](backups.md): backup pipeline, restore drill, and recovery posture.

## Live API contract and releases

- **REST endpoints and schemas:** FastAPI serves the live OpenAPI contract at `/docs` (Swagger UI), `/redoc`, and `/openapi.json`. The frontend consumes generated types in [`frontend/src/lib/api-types.ts`](../frontend/src/lib/api-types.ts) and generated constants in [`frontend/src/lib/api-constants.ts`](../frontend/src/lib/api-constants.ts).
- **Release history:** [GitHub Releases](https://github.com/vidithq/vidit/releases).
- **Roadmap and issue tracker:** [GitHub Issues](https://github.com/vidithq/vidit/issues).
- **Contributing guide:** [`CONTRIBUTING.md`](../CONTRIBUTING.md).
