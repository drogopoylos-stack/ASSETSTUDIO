# Asset Studio Light

A local workspace for two AI coding agents, **Claude** (Claude Code) and **GPT** (Codex), on Windows.

This branch is the light edition of Asset Studio. It has no catalog, no image, video or 3D generators, no ComfyUI and no Studio Engine.

## What it has

| Part | What it does |
| --- | --- |
| Workspace | Projects, chat with Claude and Codex, files, editor, Git, terminals, preview |
| Agent bridge | Claude calls GPT with `codex exec`. Codex calls Claude with `claude -p` |
| Skills | The bundled skills, plus skill packs to move your own skills between PCs |
| Mission Control, Plans, Workflows | What each agent does, its plans and its workflows |
| Tools for agents | Code graph (graphify), web fetch and search (Scrapling), RTK output compression |
| Dashboard, Settings | Accounts, usage and cost, plugins, skills |

## Install

Download `AssetStudioLight-Setup-<version>.exe` from [Releases](https://github.com/drogopoylos-stack/ASSETSTUDIO/releases) and run it. The full steps are in [`READ ME - Asset Studio Light.txt`](READ%20ME%20-%20Asset%20Studio%20Light.txt).

## Develop

```bash
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
cd frontend && npm ci && npm run build
cd ../backend && .venv/Scripts/python.exe -m asset_studio.main   # http://127.0.0.1:8778
```

The backend tests are the `backend/*_test.py` files. Run one from `backend/` with `python <name>_test.py`.
