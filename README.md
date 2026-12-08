# Overlook

AI game-master engine for multiplayer cosmic horror, set in a 1970s hotel.

## Run locally for testing

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), and Node.js/npm.

### 1. Install dependencies

From the repository root:

```powershell
uv sync
cd frontend
npm ci
cd ..
```

### 2. Configure an LLM provider

The backend uses the generic OpenAI-compatible client by default. It can talk to OpenAI, OpenRouter, or compatible local runtimes such as LM Studio, Ollama's OpenAI-compatible endpoint, or `llama.cpp` server. Settings can be provided as process environment variables or in a root `.env` file (which is ignored by Git). Environment variables override `.env` values. Never commit API keys.

For OpenRouter, set a valid API key:

```powershell
$env:OVERLOOK_LLM_PROVIDER = "openrouter"
$env:OVERLOOK_LLM_API_KEY = "your-openrouter-api-key"
$env:OVERLOOK_MODEL = "openrouter/auto"
```

For a local OpenAI-compatible server, select the generic provider and configure its API root and model. Authentication is optional:

```powershell
$env:OVERLOOK_LLM_PROVIDER = "openai-compatible"
$env:OVERLOOK_LLM_BASE_URL = "http://localhost:1234/v1"
$env:OVERLOOK_MODEL = "your-local-model-id"
```

You can put these same settings in `.env`, for example:

```dotenv
OVERLOOK_LLM_PROVIDER=openai-compatible
OVERLOOK_LLM_BASE_URL=http://localhost:1234/v1
OVERLOOK_MODEL=your-local-model-id
# OVERLOOK_LLM_API_KEY is only needed if your endpoint requires authentication.
```

`OVERLOOK_LLM_PROVIDER` defaults to `openai-compatible`; `OVERLOOK_LLM_BASE_URL` defaults to `http://localhost:1234/v1`. Set `OVERLOOK_MODEL` to the model identifier served by your endpoint; it has no generic default, and startup fails with a clear error if it is unset. The selected client is used for Keeper, NPC Voices, and Narrator calls. To use OpenRouter through the generic client, keep the provider as `openai-compatible` and set its URL, model, and API key; this uses standard OpenAI-compatible behavior and does not add OpenRouter attribution headers or OpenRouter-specific cost parsing. To enable those extras, set `OVERLOOK_LLM_PROVIDER=openrouter`.

Narrator output is limited by `OVERLOOK_NARRATOR_MAX_TOKENS` (default `500`). Increase it for models that spend more tokens reasoning before producing prose; it applies to each Narrator request. For example:

```dotenv
OVERLOOK_NARRATOR_MAX_TOKENS=2400
```

Keeper action interpretation sends `OVERLOOK_KEEPER_MAX_TOKENS` output tokens per request (default `400`). If the response is cut off, it may continue up to `OVERLOOK_KEEPER_MAX_CONTINUATIONS` times (default `2`), with a combined output-token request budget of `OVERLOOK_KEEPER_MAX_OUTPUT_TOKENS` (default `1200`). These are per Keeper action, not context-window settings. For example, a local thinking model might need a larger budget:

```dotenv
OVERLOOK_KEEPER_MAX_TOKENS=2000
OVERLOOK_KEEPER_MAX_OUTPUT_TOKENS=6000
OVERLOOK_KEEPER_MAX_CONTINUATIONS=2
```

Each response's generation allowance must fit the server's available context after the prompt. With llama.cpp, check the server startup output for the loaded model's context and the actual slot context; `--ctx-size` configures that context, while request `max_tokens` bounds each generation. The model card advertises a 131,072-token context, but the usable context is constrained by the server's `--ctx-size`, memory, and build/configuration. Mellum is a thinking model: reasoning tokens consume generation budget too, not just the final JSON. Start by raising Keeper output budgets moderately and inspect `finish_reason`/`truncated` logs; don’t assume the model's advertised context is the server's active context.
### 3. Start the backend

From the repository root, in the terminal with the key configured:

```powershell
uv run python -m backend.gateway.main
```

The API is available at `http://127.0.0.1:8000`. Leave this terminal running. To use a different host or port, set `OVERLOOK_HOST` or `OVERLOOK_PORT` before starting it.

### 4. Start the frontend

Open a second terminal, from the repository root:

```powershell
cd frontend
npm run dev
```

Open the local URL printed by Vite (typically `http://localhost:5173`). The Vite development proxy forwards API requests to the backend on `127.0.0.1:8000`; the player WebSocket connects directly to that backend.

### 5. Play-test

Create a session from the lobby, or select an existing one, then join as a player and submit an action. The backend starts with no new sessions; each lobby-created session is persisted in `overlook.db` and will remain visible until deleted. The configured LLM endpoint must be running and able to serve the selected model. Stop either server with `Ctrl+C`.

### Useful checks

Backend tests, linting, and type checking (from repository root):

```powershell
uv run pytest backend/tests/
uv run ruff check .
uv run ruff format --check .
uv run pyright backend/
```

Frontend linting, TypeScript type checking, and production build (from `frontend/`):

```powershell
npm ci
npm run lint
npm run build
```
