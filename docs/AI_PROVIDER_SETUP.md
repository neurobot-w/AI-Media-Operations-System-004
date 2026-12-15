# AI provider setup

## Default routing

The default order is OpenAI first, Ollama fallback. A provider is **configured** only when its required endpoint/model/credentials exist. Reachability remains `not_tested` until a manual test request or routed generation completes. `GET /api/v1/providers` does not make a provider call.

## OpenAI

Set `OPENAI_API_KEY` and `OPENAI_MODEL`. The adapter constructs `AsyncOpenAI` lazily, uses the Responses API asynchronously, applies `LLM_REQUEST_TIMEOUT`, and disables SDK-internal retries so the application router owns bounded retry/fallback behavior. Optional `OPENAI_BASE_URL` supports a compatible endpoint override. Do not put the key in a URL or commit it.

The dashboard's **Send test request** action submits a minimal request and shows the actual output/latency. With no key or model, it reports `not_configured`; it does not claim OpenAI is available.

## Ollama

Set `OLLAMA_BASE_URL` to the OpenAI-compatible `/v1` endpoint and `OLLAMA_MODEL` to a model already available at that server. For local Ollama, the common endpoint is `http://localhost:11434/v1`; from a container, configure a host- or network-reachable URL instead. `OLLAMA_API_KEY` is optional and is sent as a bearer credential when non-empty.

The adapter calls stateless `/v1/chat/completions`, not the stateful Responses API. It does not assume a given Ollama model supports every capability. Structured-output requests use JSON Schema when requested, and returned JSON is validated by Pydantic. A 404/422 capability/endpoint failure is categorized and does not trigger silent fallback. No model is pulled or downloaded automatically.

## Fallback policy

OpenAI remains primary while healthy. The router applies at most `LLM_MAX_RETRIES` additional attempts for rate limits, timeouts, network errors and temporary service errors, then tries the configured fallback if enabled. An unconfigured primary can route to a configured fallback. Authentication, malformed/invalid requests and unsupported capabilities do not silently fail over. If both providers fail, the operation reports a safe categorized failure; it never invents a response.

The dashboard displays provider configuration separately from availability, configured model, last check time, last successful check, sanitized last error, route roles, fallback setting and most recent manually tested provider. Raw exception text, credentials and prompt/response bodies are not returned.

## Manual API test

```bash
curl -i -X POST http://localhost:8000/api/v1/providers/test/openai \
  -H "X-Admin-Token: $ADMIN_API_TOKEN"

curl -i -X POST http://localhost:8000/api/v1/providers/test/ollama \
  -H "X-Admin-Token: $ADMIN_API_TOKEN"
```

A live provider test is an actual external model request and may incur cost for OpenAI. Do not run it automatically in CI. Browser actions send an idempotency key; repeating the same key within five minutes returns `409` instead of dispatching another model request. Send a new key for a deliberate retry.

## Phase 2 research agents

The Niche Intelligence, Trend Discovery, Opportunity Scoring, Competitor Analysis, and Content Strategist agents use the same provider-neutral router. Source strings are treated as untrusted data. If no model is available, deterministic/evidence-rule fallbacks are used where supported; the interface reports unknown evidence rather than manufacturing metrics. Proposal drafting is a deliberate user action and may incur model usage. Never treat model-generated angles, source suggestions, or scores as verified facts or production instructions.
