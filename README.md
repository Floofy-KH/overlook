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

### 2. Configure the OpenRouter API key

The backend uses OpenRouter for Keeper and narration calls. Set `OVERLOOK_OPENAI_KEY` to a valid OpenRouter API key in the same terminal where you will launch the backend. Do not use a placeholder such as `dummy`.

PowerShell:

```powershell
$env:OVERLOOK_OPENAI_KEY = "your-openrouter-api-key"
```

Optional: choose the model (defaults to `openrouter/auto`):

```powershell
$env:OVERLOOK_MODEL = "openrouter/auto"
```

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

Create a session from the lobby, or select an existing one, then join as a player and submit an action. The backend starts with no new sessions; each lobby-created session is persisted in `overlook.db` and will remain visible until deleted. The backend requires a valid OpenRouter key to interpret player actions. Stop either server with `Ctrl+C`.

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
