# LLM providers

The LLM does four jobs: cleaning the extracted page down to the article, the pronunciation pass in normalize, the episode summary, and choosing chapter boundaries and titles. All four go through one configured provider.

Set the provider, model, and key under Settings > Services > LLM (or environment variables; see [Environment variables](environment-variables.md#llm-provider)). Every setting here is tunable at runtime: if you switch providers, the next job uses the new one. API keys are masked when read. The model dropdown fetches the provider's live model list and sorts it alphabetically. Use "Test provider" before saving to verify a draft URL and credential without generating content.

| Provider | Requires | Notes |
|---|---|---|
| `openai-compatible` | `OPENAI_BASE_URL`, `OPENAI_API_KEY` | Any server that speaks the OpenAI chat API, such as llama.cpp, vLLM, LM Studio, or a hosted service |
| `anthropic` | `ANTHROPIC_API_KEY` | Base URL is fixed |
| `openrouter` | `OPENROUTER_API_KEY` | Base URL is fixed |
| `ollama` | `OLLAMA_BASE_URL` | Typically `http://host.docker.internal:11434/v1` for Ollama on the compose host |

Provider-specific fields display in the UI only under the selected provider.

## Tuning

`LLM_TEMPERATURE` (default 0.7), `LLM_MAX_TOKENS` (16000), `LLM_TIMEOUT_SECONDS` (300), and `LLM_RETRY_COUNT` (3) apply to every call. `LLM_REASONING_EFFORT` (`none` by default) controls reasoning on models that support it. Leave it at `none`: a thinking model may spend its token budget before it writes the narration text.

`LLM_CLEANUP_WINDOW_CHARS` (12000) bounds how much of a long article each cleanup call sees, and `LLM_PRONUNCIATION_CONCURRENCY` (4) parallelizes the normalize pass.

A local model works: cleanup and summary are not demanding tasks. If cleaned articles are returned truncated or mangled, compare the model's context length with the typical article size before blaming the prompt.

The cleanup prompt is editable under Settings > Content > Cleanup prompt. All four prompts (`cleanup`, `summary`, `pronunciation`, `chapters`) can be read, replaced, and reset via `/api/v1/prompt?kind=<name>`; `cleanup` is the default.

[< Docs index](README.md)
