# Asset Studio Light

A local workspace for two AI coding agents, **Claude** (Claude Code) and **GPT** (Codex), on Windows.

This branch is the light edition of Asset Studio. It has no catalog, no image, video or 3D generators, no ComfyUI and no Studio Engine.

## What it has

| Part | What it does |
| --- | --- |
| Workspace | Projects, chat with Claude and Codex, files, editor, Git, terminals, preview |
| Tasks for other agents | In a chat, ask for GPT, for Claude, or for Claude on your account 2. The task runs on a card, and the answer returns to the chat. No time limit, and a shell when you ask for it |
| `/ask` | One question on the side. The agent answers it and the main turn goes on |
| Agent profiles | A subagent on an exact model at an exact effort, for example Opus 5.6 at xhigh |
| Connectors | `/mcp` shows which MCP servers this project uses. One that the project never used is off |
| GPT pictures | Pictures that Codex makes show on a card in the chat that asked for them |
| Token savings | A warning before an expensive restart of a chat, smaller screenshots, a limit on pictures in the main chat |
| Skills | The bundled skills, plus skill packs to move your own skills between PCs |
| Mission Control, Plans, Workflows | What each agent does, its plans and its workflows |
| Tools for agents | Code graph (graphify), web fetch and search (Scrapling), RTK output compression |
| Dashboard, Settings | Several Claude accounts, usage and cost, plugins, skills |
| Phone access (off) | Settings → Phone. The chats on your phone, on their own port (8779) |
| Team (off) | Settings → Plugins → Team. Share a board and tasks with a person on another PC |

The main port (8780) has no password. It answers this PC only: other web sites and tunnels are refused.

**Together with the full Asset Studio:** both can run at the same time. The full Studio uses port 8777, and 8778 for its phone access. Light before 2026.12.30 used 8778. An update moves it to 8780.

## Install

Download `AssetStudioLight-Setup-<version>.exe` from [Releases](https://github.com/drogopoylos-stack/ASSETSTUDIO/releases) and run it. The full steps are in [`READ ME - Asset Studio Light.txt`](READ%20ME%20-%20Asset%20Studio%20Light.txt).

## Develop

```bash
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
cd frontend && npm ci && npm run build
cd ../backend && .venv/Scripts/python.exe -m asset_studio.main   # http://127.0.0.1:8780
```

The backend tests are the `backend/*_test.py` files. Run one from `backend/` with `python <name>_test.py`.
