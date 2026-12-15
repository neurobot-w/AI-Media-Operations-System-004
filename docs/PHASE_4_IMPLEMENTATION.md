# Phase 4 — Documentary writing operations

Phase 4 adds a durable, human-controlled documentary-writing workflow after Phase 3 research. It creates a narrative brief, story architecture, chapter-level narration, textual scene/sequence concepts, and editorial/integrity records. It does **not** generate, acquire, edit, or publish media.

The implementation keeps the existing Phase 2 and Phase 3 review gates authoritative: a project cannot be created from an unapproved proposal or a dossier that is not completed, reviewed, and explicitly marked ready for future development. These are process gates, not certifications of historical truth.

## Human workflow

1. A human approves a Phase 2 proposal and completes Phase 3 research review.
2. In **Script Studio** (`/intelligence/scripts`), the user selects that proposal and its matching, completed, reviewed dossier.
3. Model processing is opt-in per project. The UI defaults the consent checkbox off and will not submit creation until a user enables it. The API schema also defaults it to `false`; creation and start independently enforce the stored consent. Project creation itself does not call a model. A later start may send the approved proposal and bounded dossier context to the configured provider.
4. The worker revalidates proposal/dossier readiness and processes bounded, checkpointed stages: research-to-narrative synthesis, narrative architecture, audience-retention planning, and a durable human story-approval checkpoint.
5. The workflow pauses at that checkpoint. A human can approve the architecture or create a new narrative revision. Only after story approval does the worker draft narration chapter by chapter, plan scenes as text, run an editorial spoken-language review, and check script integrity.
6. Integrity and editorial blockers, qualifications, claim coverage, and open supplemental research requests are displayed for review. Final human approval is available only after required checks pass, major/critical editorial findings are resolved, and research requests are closed.
7. Final approval marks the version immutable. Revisions create new version records; prior content is not overwritten. JSON export includes the version, provenance references, and truth-limit disclaimer.

Pause, resume, retry, cancellation, and durable run checkpoints are persisted through the existing PostgreSQL-backed intelligence worker/job system. A pause/cancel is observed at workflow boundaries; it does not promise to interrupt an in-flight provider request.

## Research and integrity boundaries

- Phase 2 proposal status must remain `approved`.
- The linked Phase 3 dossier must be `reviewed`, have outcome `ready_for_future_development`, pass its stored readiness gates, and have a completed research run with a cut-off timestamp. Readiness is rechecked before a workflow starts and when context is reloaded.
- Research context is bounded by server-side claim and character caps. Defaults are 50,000 context characters, 24 model calls, 30,000 reserved output tokens, 6,000 output tokens per agent call, 12 chapters, and a 60-minute requested-runtime ceiling. Operators can adjust these bounds through `SCRIPT_*` settings; schema bounds remain in force.
- Narration uses dossier claim IDs. References outside the linked dossier, factual blocks without references, editorial blockers, required qualifications, and unresolved research requests can block final approval.
- Claim linkage and integrity checks measure traceability/process only. They do not authenticate a source, confirm a quotation, or establish historical truth. Human editors remain responsible for fact-checking, attribution, sensitivity, rights, and approval.
- Scene/sequence records are textual concepts only. Phase 4 creates no image, audio, video, thumbnail, or publication artifact and does not authorize Phase 5.

## Persistence and migration

Migration `7b4b6f16c94a` follows Phase 3 revision `5d0a9c47f2b1`. It adds script projects/runs/agent runs, immutable script versions, chapters and narration blocks, claim references, textual scenes, editorial reviews, approval events, and supplemental research requests. It also adds the nullable `script_project_id` relationship to `intelligence_jobs`, so the existing worker can lease and resume script-development work. SQLite-compatible batch alteration is used for this job-table change.

The workflow stores durable run state and stage statuses in `ScriptRun.state_json`/`stage_status`; script content and human review events use normalized versioned tables. The application never calls `metadata.create_all()` at startup. Apply migrations through Alembic before running workers:

```bash
python -m alembic -c apps/api/alembic.ini upgrade head
```

## API surface

All routes are under the protected `/api/v1/scripts` prefix:

| Operation | Route |
| --- | --- |
| List/create projects | `GET/POST /projects` |
| Project detail/start | `GET /projects/{project_id}`, `POST /projects/{project_id}/start` |
| Narrative read/revision/story approval | `GET /projects/{project_id}/narrative`, `POST /projects/{project_id}/narrative/revise`, `POST /projects/{project_id}/narrative/approve` |
| Version history/retrieval/script revision | `GET /projects/{project_id}/versions`, `GET /versions/{version_id}`, `POST /projects/{project_id}/revise` |
| Scene and integrity views | `GET /projects/{project_id}/scenes`, `GET /projects/{project_id}/integrity` |
| Supplemental research | `GET/POST /projects/{project_id}/research-requests`, `POST /projects/{project_id}/research-requests/{request_id}/resolve` |
| Workflow controls | `POST /projects/{project_id}/pause`, `/resume`, `/retry`, `/cancel` |
| Final editorial decision | `POST /projects/{project_id}/approve`, `/reject`, `/request-changes` |
| Structured JSON export | `GET /projects/{project_id}/export` |

Mutation endpoints use the established idempotency-key guard. The global admin-token protection remains authoritative.

## Frontend

The Script Studio lists projects, limits creation choices to approved proposals and matching ready dossiers, and requires explicit consent before submitting the project. It surfaces readiness, run checkpoints, chapter outlines, human approval actions, narration with claim IDs/qualifications, editorial findings, integrity coverage, scene concepts, supplemental research requests, version history, and JSON export. It polls only while a project is in an active queued/running/retrying state. The dashboard navigation labels Phase 4 as writing-only and keeps media production unavailable.

## Configuration

See the Phase 4 variables in `.env.example` and `apps/api/app/core/config.py`:

| Setting | Default | Purpose |
| --- | ---: | --- |
| `SCRIPT_DEFAULT_RUNTIME_MINUTES` | 15 | Default requested runtime |
| `SCRIPT_WORDS_PER_MINUTE` | 135 | Runtime/word allocation estimate |
| `SCRIPT_MAX_RUNTIME_MINUTES` | 60 | Maximum configured project runtime |
| `SCRIPT_MAX_CHAPTERS` | 12 | Server-side chapter ceiling |
| `SCRIPT_MAX_REVISION_ATTEMPTS` | 2 | Revision cap |
| `SCRIPT_MAX_MODEL_CALLS` | 24 | Per-run model-call cap |
| `SCRIPT_MODEL_OUTPUT_TOKEN_BUDGET` | 30000 | Per-run reserved output budget |
| `SCRIPT_MAX_OUTPUT_TOKENS` | 6000 | Per-agent output-token ceiling |
| `SCRIPT_MAX_CONTEXT_CHARS` | 50000 | Maximum model context size |

These limits are application-side controls. Provider billing, quotas, retention, and terms still apply.

## Tests and verification

`apps/api/tests/test_storytelling.py` covers explicit consent, approved-proposal/research readiness gates, worker execution through the human story checkpoint, narrative revision/versioning, chapter narration, scene and integrity persistence, claim traceability, export, and immutable final approval. `test_workflow_and_migrations.py` checks Phase 4 SQLite upgrade/downgrade compatibility. `apps/web/tests/script-studio.test.tsx` covers default-off model consent and the human story/final approval flow. Provider calls are mocked; the suite does not perform live model, connector, PostgreSQL, or hosting checks.

Run `./scripts/verify.sh` for the complete backend/frontend quality gate.
