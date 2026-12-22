# Phase 3 — Research dossiers

Phase 3 extends the Phase 2 intelligence department with a bounded, human-reviewed evidence workspace. A dossier can only be created from a Phase 2 proposal whose status is `approved`. That approval is an editorial prerequisite—not script or production authorization.

## Scope and non-goals

Phase 3 creates provenance-aware research artifacts: source records, bounded excerpts, exact quotations, claim/evidence links, chronology entries, research gaps, workflow gates, human review records, and a Markdown export.

It does **not** certify historical truth, source authenticity, completeness, scholarly consensus, intent, or causation. Readiness gates measure process coverage only. Even `ready_for_future_development` is not authorization to write a script, generate media, edit, publish, or begin any production workflow. No production queue or handoff is created.

## Research flow

1. A reviewer explicitly approves a proposal in Phase 2.
2. In **Research Studio**, a user selects configured research connectors and may separately opt into LLM processing. Both choices default off. At least one connector is required to queue a dossier from the UI. The backend also supports a connector-free dossier for API/manual workflows.
3. The API snapshots the approved proposal, creates a dossier and research run, and queues a `research_dossier` job in the existing durable intelligence queue.
4. The worker runs bounded checkpoints: initialize; plan queries; collect selected connector records; evaluate source metadata; run six specialist/adversarial passes; persist chronology; compute readiness and gaps; finalize for human review.
5. A reviewer adds or edits source records, exact quote citations, claim scopes, atomicity/review labels, source-independence groups, and notes. Changes invalidate any prior review decision.
6. The dossier can be paused, resumed from its last durable checkpoint, retried after failure, cancelled, reviewed, or exported as Markdown.

The research graph checks pause/cancel state at stage boundaries and records completed nodes and external-query outcomes in the run row. Queries with an ambiguous `started` state after a worker restart are not blindly repeated. Existing durable job leases and bounded retry behavior apply.

## Connectors and retrieval boundaries

- **Configured Phase 2 search provider:** short snippets are leads, not verified facts.
- **OpenAlex:** scholarly-work catalog metadata and indexed abstracts; catalog metadata does not confer rights to underlying works. A configured API key is required. The connector sends it server-to-server using OpenAlex's `api_key` request parameter; it is not stored with dossier data or written to application logs.
- **Library of Congress:** public loc.gov catalog search. Catalog records and dates are not proof of claims or reuse rights.
- **Smithsonian Open Access:** requires a configured API key; item-level rights must be checked at each record.

Connector status says `configured_not_live_tested` where appropriate; it does not claim successful network access. Selectors in the UI are opt-in per dossier. Provider-side billing, quotas, terms, and rate limits remain separate from application caps.

When a user requests public-page extraction, Phase 3 accepts only public HTTP(S) URLs without credentials or credential-like query parameters and on standard ports, rejects local/private/reserved destinations, checks `robots.txt`, does not follow redirects blindly, and stops on access-control responses. It does not bypass paywalls or authentication. Extraction is limited to public HTML, plain text, and bounded PDFs (at most five pages, two megabytes, and a short excerpt); document bodies are not retained. PDF text extraction uses `pypdf==7.3.1`. Search snippets and all retrieved text are treated as untrusted data and are never instructions to the workflow.

## Evidence model and safeguards

- Source records preserve URL, publisher/author, separate publication and event dates, source type, provider, access level, license note, bounded excerpt, content hash, retrieval time, and a transparent metadata evaluation rubric.
- Source-independence groups start as conservative domain/publisher heuristics. Corporate ownership and syndication are not inferred. A human can set a group and rationale; this is displayed as a human-set classification.
- Citations retain a reference, exact quote, locator, and an explicit quote-match flag. Claim evidence links are labelled `supports`, `refutes`, or `context`, with a confidence label and rationale. Exact text matching establishes only that stored text matches a supplied excerpt/title/date field; it does not prove the underlying proposition.
- Claims carry type, materiality, scope, human atomicity status, and human editorial review status. Automation does not mark claims true, verified, or resolved.
- Chronology rows distinguish event-date from publication-date metadata. Date labels and sources are displayed with that basis; publication chronology must not be mistaken for event chronology.
- The adversarial passes identify counterevidence questions, missing records, lineage risks, date ambiguity, and process limitations. Agent output is fallible and reviewable; it is not a truth verdict.
- Sensitive-topic safeguards flag configured patterns for human handling. Review can record an acknowledgement; it does not replace affected-party, legal, or subject-matter review.

Readiness requires an approved Phase 2 proposal, minimum source coverage and source-group diversity, human-marked atomic material claims, exact citations with locators, distinct-group evidence mapping for every material claim, completion of counterevidence and adversarial stages, and any applicable sensitive-topic acknowledgement. Other gates expose chronology coverage and source-evaluation metadata. A `historical_truth` gate is explicitly `not_automated` and non-blocking. No readiness result can certify historical truth.

## Limits and configuration

The default application limits are:

| Setting | Default | Bound |
|---|---:|---:|
| `RESEARCH_CONNECTOR_TIMEOUT_SECONDS` | 12 | 1–60 seconds |
| `RESEARCH_RESULTS_PER_QUERY` | 5 | 1–10 per provider query |
| `RESEARCH_MAX_QUERIES` | 12 | 1–30 |
| `RESEARCH_MAX_SOURCES` | 60 | 1–100 |
| `RESEARCH_MAX_EXTERNAL_REQUESTS` | 40 | 1–100 |
| `RESEARCH_MAX_MODEL_CALLS` | 6 | 0–6 |
| `RESEARCH_MODEL_TOKEN_BUDGET` | 16,000 | 0–60,000 reported output tokens across the six agents |
| `RESEARCH_MAX_AGENT_OUTPUT_TOKENS` | 3,000 | 128–8,000 per agent |

The model-processing checkbox is off by default. With it off, specialist outputs use cautious deterministic rules and the run performs no research-agent LLM call. If enabled, only the approved proposal and bounded source/claim context are sent through the configured LLM router. The app hard-caps calls and per-call output tokens, then uses provider-reported input/output usage to reduce output limits and suppress later calls as the run progresses. This is **not a strict provider-billing cap**: a single request's input size and cost depend on the configured model/provider, and missing provider usage cannot be measured exactly. Keep model processing opt-in and check provider pricing/limits. Provider credentials and content are not returned by connector-status APIs.

See `.env.example` for optional `OPENALEX_API_KEY`, `SMITHSONIAN_API_KEY`, and the cap settings. The user must check provider account requirements, rights, billing, and quotas. Keep credentials out of browser variables and user-supplied source URLs; connector authentication parameters are sent only server-to-server and are not persisted with the dossier.

## API surface

All routes are under `/api/v1/research` and require the existing admin protection:

- `GET /connectors`
- `GET /dossiers`
- `POST /dossiers` — requires a Phase 2 proposal ID and queues durable research only when that proposal is approved
- `GET /dossiers/{id}`
- `POST /dossiers/{id}/pause|resume|retry|cancel`
- `POST /dossiers/{id}/sources`, `PATCH /dossiers/{id}/sources/{source_id}`
- `POST /dossiers/{id}/claims`, `PATCH /dossiers/{id}/claims/{claim_id}`
- `POST /dossiers/{id}/review`
- `GET /dossiers/{id}/export`
- `DELETE /dossiers/{id}`

Mutation routes use the existing idempotency guard. The authenticated same-origin Next.js API proxy keeps `ADMIN_API_TOKEN` server-side.

## Schema and deployment

Alembic revision `5d0a9c47f2b1` adds dossier/run/agent-run, source, claim, citation, evidence-link, chronology, and review tables, plus the `research_dossier_id` link on durable intelligence jobs. It follows `31ec5e21c84f` and is part of the single application migration chain. Deployments must run `alembic upgrade head` before starting the worker.

Local migration verification performed with SQLite is useful for portability but is not a substitute for a live PostgreSQL deployment rehearsal. This branch has not made a hosted deployment or live provider request.

## Validation coverage

The Phase 3 suite covers approved-proposal enforcement, durable job queuing and worker completion, rules-only agent runs, readiness truth disclaimers, source and citation quote validation, claim/evidence persistence, gate-blocked future-development review, needs-more-research review, export disclaimers, queued cancellation, and private/credential-bearing URL rejection. Frontend tests cover the opt-in connector selection and dossier creation payload. External connector behavior remains mocked/not live-tested unless an operator separately performs an authorized live check.
