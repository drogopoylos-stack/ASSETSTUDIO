# Asset Studio

**A local-first desktop studio for running coding agents on your own machine — and for making the
game assets they need.**

One window that holds every project you work on, the agents working in them, the files they are
changing, the git branches they are changing them on, the running game they are changing them for,
and a 3D studio for building the assets that go in it. Nothing leaves the machine except the model
calls you choose to make.

It began as a 2D/3D asset pipeline (that half is still here, [further down](#the-asset-pipeline)).
Most of what it is now grew around the other problem: an agent is fast, and almost all of the time
that used to be spent typing is now spent **watching, checking and correcting** — so the tools that
make watching cheap are the ones that matter.

```
Python FastAPI backend  ·  React + TypeScript + Tailwind UI  ·  Electron shell
209 HTTP routes  ·  1,169 checks across 24 test files  ·  no account, telemetry off by default
```

---

## Contents

1. [The chat](#1-the-chat) — the agent, and everything you need to see while it works
2. [Many agents, many windows](#2-many-agents-many-windows) — panes, and knowing what each one is doing
3. [Workspaces, worktrees and git](#3-workspaces-worktrees-and-git)
4. [localhost](#4-localhost) — the running game, and what an agent may do to it
5. [graphify](#5-graphify) — the code knowledge graph
6. [The Studio Engine](#6-the-studio-engine) — the forge, the editor, the library
7. [What agents are told](#7-what-agents-are-told) — every note, with a switch and a token price
8. [The asset pipeline](#the-asset-pipeline) — 2D and 3D generation
9. [Install](#install)
10. [Under the hood](#under-the-hood)

---

## 1. The chat

The composer drives a real **Claude Code** session in the project folder — the same CLI, the same
transcript on disk, the same sessions you can pick up in a terminal. What the Studio adds is
everything around it.

| | |
|---|---|
| **Live streaming** | A persistent `stream-json` process per project. Tool calls, thinking, diffs and results arrive as they happen, not at the end. |
| **Edit a past prompt** | claude.ai-style rewind: change something you said ten turns ago and restart from there. The transcript is truncated and the session resumed. |
| **Model and effort** | Pick the model per project and the reasoning effort per model. The list is **learned from the turns your account actually runs**, so it never offers you something you cannot use. |
| **Context meter** | How full the window is, and how far from a compaction — read from the session's own hook events, not guessed from the transcript. |
| **Plan usage** | Session (5h) and Weekly (7d) buckets against your real plan limits, each model's bucket separately. |
| **What a turn cost** | Banked per turn: tokens in and out, cache reads, dollars. And tokens/sec per workspace, so you can see which model is actually fast here. |
| **`/btw` side notes** | Say something to a turn that is already running. It is delivered **into** the turn rather than queued behind it. |
| **`/ask` side question** | Ask something about the conversation while the agent works. A popup answers from a copy of the chat; the running turn does not see it and does not stop. Claude, Codex and the engines on Claude Code. |
| **Connectors per project** | `/mcp` lists every MCP server with its state, and one switch per project. A connector that no chat of a project ever used starts off there, so its tool names cost nothing. |
| **Engine notes on demand** | The Studio engine's notes stay out of the prompt until they are needed: `/SE` gives them to a conversation, and an agent can read them by itself. |
| **Agents at an exact model and effort** | Every chat can start a subagent as `<model>-<effort>`, for example `haiku-5-5-low`. |
| **Several Claude accounts** | Settings → Coding agents keeps each login in the credential store of the OS and switches between them. |
| **Game review** | A panel beside the chat with every model, picture, sound and video of the project: look, compare, approve, or send a change request to an agent. |
| **Scheduled messages** | Send a message in 20 minutes, or every weekday at 09:00. |
| **Voice input** | On-device speech to text in the composer. Free, private, no key. A Groq cloud engine is available if you want it. |
| **Checkpoints** | A checkpoint before every turn: see exactly what the agent changed, and revert it. |
| **Skills** | Every installed Claude skill listed, each one switchable, with when it was added. |
| **Auto-learn** | Off by default. Mines finished transcripts for validated build patterns and banks them as reusable skills — with a local model doing the polishing, so it costs no tokens. |
| **Output styles** | The Studio's own writing styles for the agent, on a switch. |
| **Sessions survive a restart** | Session stdin is held outside the backend. Restart the backend, close the window — the turn keeps running and reattaches. |

### More than one engine

Every agent below runs **in the project folder**, and the first three stream into the same live
transcript the feed already tails — so they get the full chat, context meter, effort and permission
controls, with their own sessions and their own context.

| Agent | How it runs | Needs |
|---|---|---|
| **Claude Code** | Primary agent, full live transcript | `npm i -g @anthropic-ai/claude-code` |
| **Kimi K3** (1M) | The same engine pointed at Moonshot's Anthropic-compatible API | a Moonshot key |
| **Qwen** | The same engine pointed at Alibaba DashScope | a DashScope key |
| **OpenAI Codex** | its own conversation per folder, streamed into the feed through `codex app-server`; sign in from the chat box (ChatGPT, a code, or an API key); models and efforts come from Codex itself | the chat box's Install button, or `npm i -g @openai/codex` |
| **Antigravity** | Google's `agy` CLI in the chat; also makes Nano Banana images on a Google sign-in | install it from Google, sign in once |
| **Gemini CLI** | `gemini -p`, headless; the model list comes from your Gemini API key | `npm i -g @google/gemini-cli` |
| **Cursor Agent** | `cursor-agent -p`, headless | `curl https://cursor.com/install \| bash` |

And **any other model you like**: add a chat engine in Settings and it appears in the composer like
the rest. One-click starting points for DeepSeek, Z.ai GLM, MiniMax, OpenRouter, Ollama, LM Studio,
Groq, xAI Grok, Together and Mistral — Anthropic-protocol ones go straight through, OpenAI-protocol
ones through a built-in Messages ⇄ chat-completions bridge.

There is also a **real terminal** (a pty, not a pipe) for any CLI that draws its own full-screen
interface, so an agent's own TUI keeps its own face inside the Studio.

---

## 2. Many agents, many windows

The workspace is a **grid of panes**, not a fixed layout. Every pane is a cell on one grid — the
seams *are* the grid tracks — so nothing can fall out of line. Drag a pane onto another to trade
places, blow one up to the whole window and put it back, and it keeps its scroll, its running turn
and whatever you had half-typed.

- **A pane is a chat, an agent, a file, an image, a 3D model or a rendered page.** Layout presets,
  draggable seams, per-pane tabs, and a tab can be dragged into another pane.
- **Each pane has its own project and its own conversation.** Two projects side by side, each with
  its own agent, is the normal case rather than a trick.
- **Drag a project onto a pane** to open it there. Drop a folder from Windows onto the workspaces
  list and it becomes a workspace.

### Seeing what an agent is actually doing

| | |
|---|---|
| **Running agents** | A live count in the bottom bar, and a dot on every project in the rail that has a turn in flight — with the colour of the agent that is running. |
| **Subagents** | What the Task tool *actually did*, not just what it reported: the card carries the prompt, the tools, what it inherited, how full its context got, and what it cost. Open one in its own pane and continue it from there. |
| **Build phases** | A phase list beside the chat that the agent keeps current as it works, so a long job is legible without reading the transcript. |
| **Who changed what** | File changes are attributed to the agent that was running, and you are warned when two agents touch the same code. |
| **Mission Control** | One command centre across *every* Claude Code project on the machine, not just the ones open here. |
| **Workflows** | A live dashboard of the Workflow tool's multi-agent runs — phases and agents as they go. |
| **Bottom bar** | CPU, RAM, GPU, VRAM, temperature, disk, the Claude CLI version, the running-agent count, and whether the headless browser is up. Choose what it shows. |
| **Notifications** | An OS toast and a taskbar flash when a turn finishes, on a switch. |
| **Stray windows** | A sweeper keeps automation-spawned windows off your main screen (Windows only). |

---

### Your chats on your phone

In **Settings → Phone**, switch **Phone access** on. For any network, set up **Use it anywhere** once: **Cloudflare** is the fastest, **Tailscale** is the other choice. You sign in once with **your own** free account, and the Studio makes the address there; nobody else's account is involved. Cloudflare needs Node.js, and the Studio can install it. Then select **Make a code** and scan the picture, or open the address and type the code. The code works once, for five minutes. Every Studio makes its own codes, so a phone reaches only the PC that paired it. A phone in use stays connected; only after 180 days without use does it need a new code.

On the phone you follow a chat live in the compact layout, open a step to see its command and output, answer, send messages and pictures, and stop a turn. The list shows the last used workspace first, with one line for each agent at work. The microphone writes Greek or English; the speech model runs on your PC. The model button chooses the agent, the model and the effort; without a choice, a message uses what this PC last used in that project. The approval mode is always the one set on the PC. **+** starts a new chat. Pictures, video and sound that the agent names show in the chat, and **files changed** opens the changes of the last turn. When an agent asks for permission, you answer with one tap.

Switch **notifications** on with the bell: the phone tells you when a turn ends or an agent waits for you. On an iPhone, add the page to the Home Screen first. On Android, select **Install** in the list: the page then opens full screen, with its own icon, like an app. The message is encrypted on your PC; the phone maker's push service carries it and cannot read it. The PC stays awake while an agent works (**Settings → Phone → Keep the PC awake**).

Phone access is off by default and has its own port (8778); the Studio's main port stays on this PC. Without **Use it anywhere** the phone works only on your Wi-Fi, without encryption and without the microphone. Cloudflare can read what passes through it, as for every site behind it; Tailscale cannot.

### Give a task to another provider's agent

Say it in the chat: "give this to GPT", "let DeepSeek check it", or in a GPT chat "ask Claude". The Studio starts that agent in the same folder. Its card shows in the chat, **Open pane** shows each step, and the answer goes back to the agent you talk to. It can edit files only when the chat itself edits without a question. The switch is in **Settings**: search for "other providers".

### Work together

The **Team** tab connects your Studio with another person's. One of you makes a code, the other one pastes it. The one who makes the code needs an address (the same **Use it anywhere** as for the phone, with their own account); the other one needs nothing. On the same Wi-Fi no address is necessary.

You then share one to-do list: tasks with a prompt and pictures, for either of you, sorted into projects. Each person chooses their own folder for a project; the other person does not see it. **Send to agent** gives a task to an agent in the workspace you choose. Nothing starts by itself: read a task before you send it, because the agent does what it says, on your PC and with your settings. The other person reaches only the shared tasks and their pictures, not your chats or files. What you write while the other PC is off arrives later.


**A local-first desktop studio for running coding agents on your own machine — and for making the
game assets they need.**

One window that holds every project you work on, the agents working in them, the files they are
changing, the git branches they are changing them on, the running game they are changing them for,
and a 3D studio for building the assets that go in it. Nothing leaves the machine except the model
calls you choose to make.

It began as a 2D/3D asset pipeline (that half is still here, [further down](#the-asset-pipeline)).
Most of what it is now grew around the other problem: an agent is fast, and almost all of the time
that used to be spent typing is now spent **watching, checking and correcting** — so the tools that
make watching cheap are the ones that matter.

```
Python FastAPI backend  ·  React + TypeScript + Tailwind UI  ·  Electron shell
209 HTTP routes  ·  1,169 checks across 24 test files  ·  no account, telemetry off by default
```

---

## 3. Workspaces, worktrees and git

**A folder is a workspace, and a workspace is a session.** The Studio opens the projects Claude
Code already knows, plus project folders it finds on the Desktop, in Documents and in Downloads —
on the first run, by itself. "Find my projects…" does it again later, and dragging a folder in from
Windows opens it on the spot.

The explorer is a VS Code-shaped file tree with a Monaco editor, search, rename/move/copy/delete,
a live filesystem watcher (so an agent's edit shows up immediately rather than on a slow poll), and
drag-and-drop import from the OS.

### Worktrees

Several branches of one repository, open **side by side, one agent each**. Create a worktree from
the dialog and you land in it; it nests under its parent project in the rail and gets its own
session, its own context and its own pane. A scoped subfolder can be its own workspace too.

### Source control

A git panel per workspace or worktree: status, stage, **commit, push, pull**, branch, and the whole
thing driven from the UI — including from a worktree, on its own branch. The rail shows each
project's branch beside its name.

---

## 4. localhost

Games are the point, so the running page is a first-class object.

**Find the dev server, don't guess it.** The Studio never guesses a port. It asks the OS which
ports are listening and which of those belong to a process running *inside this project*; to start
one it reads the URL the tool itself prints (Vite, Next and CRA all print one). A built `dist/` is
a snapshot — the dev server is the live answer, and it is preferred for that reason. Every game
inside a workspace is found separately, each with its own server.

**A headless browser is shared.** One Chrome for the whole Studio: the review harness, the live
link and the forge all use it. A pill in the bottom bar says which project it is for and opens or
closes it. If the PC has no Chrome it uses Edge; if it has neither it fetches a headless Chromium
itself. It is never left leaking — twelve copies of one WebGL game were once found open at once,
2.5 GB of VRAM for tabs nobody could see, and the sweep that fixes that knows which tabs belong to
other people's agents and must not be touched.

**What runs, and a Stop for it.** Click the RAM reading in the bottom bar. The panel lists every
local server (ComfyUI, a Vite server a session started, another backend) and every MCP helper
(Blender, DaVinci, Fusion, PhotoCraft, the Discord browser, Codex's tools), with the RAM of each
and who started it. Each row has a Stop; **Stop all** stops everything except the Studio itself.
Every Claude session starts one copy of each MCP server in `~/.claude.json`, and every Codex
thread starts its own, so a day of work can leave dozens behind. The green **Claude / Codex /
Studio** tags under a helper say which new sessions start it; click a tag to switch it off or on.
A session that is open keeps the helpers it started with until you stop them here. The same list
is on the Servers page.

### What an agent can do with the running game

Two tools, both off by default, both switchable in Settings.

**Visual review** — judge art, effects and UI from a **contact sheet**, never a single screenshot.
One screenshot is the wrong frame nearly every time: an effect peaks for 200 ms, a page load shows
the menu, a 40 px asset is invisible at 720p, and two runs never match. The harness drives the page
clock by hand, so you get exactly the frames you ask for, identical every run, plus the same row
again at the size the player sees it, plus numbers — `findings` and `metrics` catch a dead or
static effect for **no image tokens at all**.

**Live game link** — ask the running game a question and change it while it runs. The scene tree
with its materials, lights and cameras; the console including failed asset loads; frame cost, draw
calls, triangles and GPU objects; and synthetic input — keys, mouse, wheel, taps, swipes, with a
phone layout on request. It reads *and writes*: set a value, look, and only then put it in the file.
PlayCanvas, three.js, Babylon, Phaser, PixiJS, Cocos and plain canvas 2D, with no change to the
project. It finds the engine object even in a bundled game with no globals, and when it cannot, it
names the one line that would fix it.

---

## 5. graphify

A **live code knowledge graph** per project, kept current in the background by the Studio, that
answers *where is X*, *what calls X*, *what does X use* and *how does A reach B* with exact
`file:line`. One cheap HTTP call, a few hundred tokens, milliseconds.

```bash
curl -s --get 'http://127.0.0.1:8777/api/graphify/query' \
  --data-urlencode 'root=<project>' --data-urlencode 'q=<symbol>'
```

- **It installs itself.** No pipx, no PATH: a dedicated venv under `data/`, built on demand. On a
  bare machine — nothing on PATH, no pipx venv — install to first answer measured at ~30 seconds,
  including building a 4,669-node graph.
- **It is enforced, not advised.** A `PreToolUse` hook answers a symbol-shaped `Grep` from the
  graph automatically, and refuses a read of the multi-megabyte `graph.json`.
- **It self-heals.** Asking about a project that has never been indexed *starts* the build, so a
  workspace you never opened here still works.
- **Grep is still right for strings** — an error message, a TODO, a config value. The graph indexes
  symbols.

---

## 6. The Studio Engine

A second window: **a Blender-shaped 3D editor, a 2D editor, a library of the project's own assets, a
live mirror of the running game, and the forge an agent builds assets in.** Four tabs.

### The forge

Assets written in code, then *looked at* — Blender's loop for assets that are typed instead of
modelled. The agent's JavaScript runs inside the project's own page and its own engine, so
`import()` reaches the game's real `buildX()` rather than a copy.

The loop, in the order that costs least:

1. **Aim.** Sweep 36 angles, score every silhouette against a reference photo, and get the best
   angle and where the proportions differ back **as numbers**. No image, no image tokens.
2. **Measure.** Findings, every part's size in pixels, what touches the ground, how many surfaces
   the body is, the nodes that can be moved — hundreds of tokens instead of thousands, after every
   edit. With a reference you also get, free: the outline overlap score, where each named part
   landed as 0..1 coordinates (and the reference panel is ruled the same way, so a correction is a
   subtraction), and **what moved or vanished since your last shot under the same label** — the only
   line that catches a detail broken by accident.
3. **Look**, when the numbers stop moving. Any angle, any zoom, presets, turntables, silhouette /
   wireframe / normals passes, parameter variants side by side, and `focus` to frame *one part* so
   a 12 px detail becomes 500.
4. **Move it, with no rebuild.** Grab a part by name and rotate, move, scale or hide it; children
   come with it. The transforms come back so the ones worth keeping go into the builder.

**The bench keeps the scene between calls.** Measured on one chest: build 3.0 s, four more angles
0.6 s, an orbit 0.34 s, one part framed 0.19 s. Judging a whole asset from a single angle now costs
*more* than not. `clear:false` builds an asset a part at a time — and **the Engine window follows
the bench live**, so a person watches it happen instead of seeing it arrive finished, and can stand
where the agent is standing.

Every generation is recorded with its code, so it can be replayed, and tagged with what it *is* and
what it *depicts*, so it can be found again.

### The editor

A Blender-shaped edit tab over the project's real code: viewport navigation and overlays, a
navigation gizmo, selection and a transform gizmo, declared parameters with live rebuild,
armatures and pose mode, keyframes and playback, lights and cameras as first-class objects (and a
letterboxed look through a scene camera), and a round-trip that writes edits back to the code.

The modelling library agents import over HTTP: `weld`, `skin`, `check`, convex hull, boolean CSG,
isosurface, IK, Catmull-Clark subdivision with creases, bevel, UV unwrap with seams and packing,
texture baking, heat-diffusion skin weights, voxel remesh and relax — plus `applyEdits` and
`sceneReport` so a sidecar written in the editor does the same thing inside the game.

### Modelling in edit mode

Edit mode (Tab) has Blender's modelling tools on the selected corners: **Extrude** (E), **Inset** (I),
**Loop cut** (Ctrl+R), **Knife** (K, a level cut through the selection as the view sees it),
**Subdivide**, **Merge** (M), **Fill** (F, which bridges when two open rims are selected) and **Delete** (X).
**Prop** (O) is proportional editing, and **Mirror X** moves the mirrored corner too. The field beside the
tools changes the last step's amount, as Blender's Adjust Last Operation does.

The model is rebuilt from its code, so a tool is saved as a STEP in `studio.edits.json` (`topo`): which
corners, found by place, and how much. The steps run after the hand-moved vertices and before the
modifiers, in the game too. A drag on a mesh that has steps is saved as one more step. Every tool keeps
a closed mesh closed and its faces pointing out, and the tests check the volumes exactly. New faces
have no UVs: add an Unwrap modifier after modelling, as in Blender.

### Sculpt and shape keys

**Sculpt** in edit mode turns a drag on the mesh into a brush stroke: clay, inflate, crease, ridge, smooth,
flatten, pinch, move or noise, with a radius and a depth; Ctrl inverts it and Mirror X sculpts both sides. A
stroke is saved as a step with its path on the surface. The surface under it is refined there and nowhere
else, by longest-edge bisection, so it gets detail without slivers.

**Shape keys** (Side panel, in edit mode) are a mesh's other shapes: a smile, a blink, a fat version. **+ key**
makes one and opens it for editing; drags then shape the key, not the mesh. The slider mixes it in live. In
three and in a GLB each key is a named morph target, so a game animates
`mesh.morphTargetInfluences[mesh.morphTargetDictionary.smile]`. A modifier bakes the keys in at their
values first, as Blender does.

### Weight painting

In Pose mode, with the rig bound as **skin**, **Weights** turns a drag on the mesh into a brush for the
active bone: add, subtract (Ctrl) or set, with a radius and a strength. The mesh shows that bone's weights
as Blender's heat map, blue 0 to red 1, and follows the bone you click. The automatic weights (envelope or
heat) are computed again at every bind, so only the corrections are saved (`weights`: bone, bind-pose
place, weight) and laid on top; the other bones share what is left, and every corner still sums to 1.

### Bone constraints

Select a bone in the RIG section and add a constraint: **IK** (the bone's tail reaches for a target bone,
moving a chain of bones), **Damped track** (it points at a target bone), **Copy rotation** (it takes a bone's
turn, on the axes you choose) or **Limit rotation** (its turn stays within a minimum and a maximum, in
degrees). Each has a mix and can be turned off. They run after the pose, parent bones first, as in
Blender, and are saved on the bone. What the editor saves for a constrained bone is the pose you gave it,
not the constraint's result, so a constraint never applies twice. A GLB carries the posed result, not the
constraint: bake an animation before export, as with Blender's glTF exporter.

### Hands for a game

`ops.riggedHand({ side, chunk, fingers })` makes a hand a game can animate: one mesh of about 2,400
triangles, 20 bones (16 with three fingers), and corrective morphs. `ops.poseHand(mesh, { pose })`
poses it ('fist', 'grip', 'point', 'relaxed', or a `curl` per finger), and `ops.handClip` makes an
animation clip for a GLB export.

The anatomy comes from `ops.hand`, the hand made as one smooth field. The rig keeps it, and the tests
measure that it does:

- The skeleton is the field's own joints. The finger bases do not move between poses and the phalanges
  keep their lengths, so bones reproduce every pose.
- The weights come from the skeleton, with one rule from the anatomy: a vertex of a finger takes only
  that finger's bones and the palm's. No weight crosses to a neighbouring finger.
- A corrective is the difference between the skinned pose and the field of that pose, stored as a
  morph. Blender users sculpt these shapes by hand. Measured on the default hand, the mean distance to
  the anatomical surface falls from 0.57 to 0.39 mm in a grip and from 0.32 to 0.17 mm in a fist.

### Poly Haven references

**Assets → + Poly Haven** searches Poly Haven's free models, textures and HDRIs and downloads one into the
project. They are CC0: any use, commercial included, with no credit needed. Each download keeps a
`LICENSE.txt` with the source page, the authors, the date and the words of Poly Haven's license page.

A model is packed into one `.glb` and comes with two renders, textured and clay (the shape alone), and its
real size in metres. This is how Blender users take these assets: as references. An agent aims the forge
at the clay render and builds to the real size. Measured on Poly Haven's wooden axe: the real model scores
0.70 against its own clay render, and a crude axe built in code scores 0.10, so the score shows how far a
build still has to go. A texture set comes with a `material.json` that names its maps.

### Human references at real size

Poly Haven has props, furniture, plants, rocks and statues, but no humans and no creatures. Two free
sources fill the gap for humans. Both run in Blender in background mode, with the Studio's own Blender
profile (`data/blender_profile`), so your own Blender and its add-ons do not change:

- **Blender Studio's Human Base Meshes** (CC0): 24 realistic, stylised and primitive bodies, heads,
  hands, feet, eyes, jaws and skulls at real size (for example a male body of 1.69 m and a hand of
  0.28 m). Each one is a GLB (at most 200 000 triangles), a front render, a side render and its size.
- **MPFB2** (MakeHuman for Blender; what it makes is CC0): a human made to order in about 5 seconds,
  at the height you ask for (found by bisection, within a few millimetres), with gender, age, muscle,
  weight and proportions, and optionally a rig: `game_engine` (Unreal-style bones) or `mixamo` (Mixamo's
  bone names, so Mixamo animations drive it).

`POST /api/refs/prepare` downloads and prepares both the first time (about 100 MB, a few minutes).
`GET /api/refs/search?q=male realistic body` finds references; `POST /api/refs/human
{"height_m": 1.82, "gender": 1, "age_years": 30, "muscle": 0.8, "rig": "mixamo", "project": "<game>"}`
makes one and copies it into the game's `assets/references/`. Agents are told about these only with
`/gamemodel 3d`.

### Creatures and game models: Poly Pizza

[Poly Pizza](https://poly.pizza) has more than 10 000 low-poly game models, CC0 or CC-BY, many of them
rigged and animated, among them Quaternius's animals, characters and monsters. Its API needs a free key,
kept in the OS keychain as `polypizza` (never in a file in the repository, and never returned by a route).

- `GET /api/polypizza/search?q=wolf&animated=true&licence=CC0` finds models.
- `POST /api/polypizza/download {"project": "<game>", "id": "<id>"}` writes the `.glb`, a `LICENSE.txt` with
  the credit a CC-BY model needs, and Blender's front and side renders into the game's
  `assets/polypizza/<id>/`, and returns the size the file measures and its animations.

A library model comes at any scale (Quaternius's wolf measures 3.6 m tall in its file), so scale it to
the real size before use. Prefer CC0; a CC-BY model must show its credit in the game.

**Library → + Base models** shows both sources in the Studio: the human references with their renders
and sizes, a "Make a human" form, and Poly Pizza's search with "animated" and "CC0 only" filters. **get**
copies a model into the game.

### Watching a /gamemodel request, and the Catalog

A `/gamemodel 3d` agent builds on the forge bench after every change, so with **watching** on (the chip
at the top of the Studio Engine) the Edit tab shows the model live while the agent works. A workspace
folder that holds its game one level down shows that game's bench. When the model is done, the agent
calls `POST /api/gamemodel/publish {"project", "name", "category"}`: the bench is exported to the game's
`assets/models/<name>.glb`, Blender renders a thumbnail, and the model is filed on its Catalog shelf.
The Forge switch (Settings → Studio engine) must be on.

### Modifiers and materials

The MESH section stacks Blender's modifiers. It now also has **Array** (copies at a fixed or a relative
offset, welded if you want), **Deform** (twist, bend, taper or stretch along an axis), **Decimate** (fewer
triangles, same size) and **Boolean** (subtract, union or intersect with another part, which is then
hidden). The cutter's own position counts, so move it with the gizmo and the cut follows.

The MATERIAL section of a selected part sets its colour, roughness and metalness, and puts a downloaded
Poly Haven texture set on it, tiled per metre. A part made in code with no UVs gets box-projected UVs.
A part that shares its material with others gets its own copy first, so the change stays on that part.
The edit is saved as `parts.<key>.maps` with paths from the game folder. The game applies it with
`studio-runtime.js`; pass `THREE` in its options (a new game does) so it can make textures when its scene
has none yet.

### Curves

**Add → curve** places a tube through four points. Its CURVE section sets the profile (round, square or a
flat strap), the radius, the sides, how smooth the path is, a taper from start to end, a closed loop and
the end caps. **Tab** (or **Edit points**) shows the control points: click, Shift+click or drag a box to
choose them, move them with the gizmo or G, R and S, add one with **E** and delete with **X**. Tab again
puts them away. Only the recipe is saved (`placed[].ref.curve`), so the game's runtime builds the same
tube, in three.js and in PlayCanvas. An agent places one with `{"curve": [[x, y, z], …], "radius": 0.05}`
when it was asked with `/gamemodel` (below).

### Asking an agent: /gamemodel

The agents are told about these art tools only for a message that starts with **`/gamemodel`**, and the
message says whether the work is 2D or 3D:

    /gamemodel 3d a short sword with a wrapped grip
    /gamemodel make a 2d coin that spins, 6 frames

The command is taken off before any engine sees it (Claude, Codex or DeepSeek), and the instructions for
that one request go in front of the text: for 3D the Poly Haven references, the modelling functions,
the edits file (modifiers, edit-mode steps, shape keys, weights, constraints, clip eases, texture sets,
curves) and the editor link; for 2D the sprite files, the atlas format, placing in the running game,
and the sprite editor link. A message that names neither makes the agent ask first. Without
`/gamemodel`, the always-on notes do not mention them.

### Graph editor

Press **graph** on the timeline to see the clip's channels for the selected part or bone as curves
(X red, Y green, Z blue; position solid, rotation dashed). Keys are Blender's: a new key is Bezier with
auto clamped handles, so the curve is smooth through every key and flat on a peak, and it never
overshoots the next key. Click a key (Shift adds), drag it in time and value (whole frames; Alt for
between), and drag a handle to shape the curve (Shift breaks the two sides apart). Pick an
interpolation for the chosen keys: bezier, linear, constant, smooth, or Blender's back, bounce and
elastic. **auto handles** gives the keys their automatic handles again. A drag shows in the viewport
while it lasts, and it is one step of undo. Keys with no interpolation, from older files, stay linear.

### Export and import

**Export / import** in the side panel:

- **GLB** writes the model with its materials, rig and every clip. The clips made in the editor are
  baked frame by frame, so a Bezier, a bounce, an IK chain or a constraint exports as you see it.
- **OBJ** writes the geometry only, for any other tool.
- **Import OBJ / FBX…** converts the file to a `.glb` in the game's `assets/imported/` folder and places
  it, so the game's runtime can place it too. An FBX in centimetres (most of them) is put in metres,
  and its animations come along.

### 2D games

Phaser, PixiJS and HTML or React pages open in a 2D edit tab: **Game → Edit live**, or **Edit** on a
project that has no 3D engine. It shows the running game with its objects as boxes on top. Select,
drag, resize, turn and hide them, add an image of the project, and pause a moving game to catch
something. **Play** sends clicks and keys to the game, so you can reach the screen you want to change.

Every change is saved in the same `studio.edits.json` a 3D game uses, and Undo takes it back, live and
on disk. Agents get the same objects from the same routes (`/api/live/objects`, `/edit`, `/place`), and
`studio-runtime.js` applies the file in a shipped game: `applyStudioEdits(game, edits)` for Phaser,
`(app, edits)` for PixiJS and `(document, edits)` for a page. New games can start from a Phaser or a
PixiJS template.

### Drawing sprites

**Draw** in the 2D edit tab (or `/engine?draw=<game folder>`) opens a sprite editor. A canvas of 128 px or
less starts as pixel art; a larger one starts with the soft brush.

- Tools: pencil (P, whole pixels), brush (B, Paint's brush with hardness), eraser (E), fill (G), line (L),
  rectangle (R), ellipse (O), picker (I) and move (V). Shift keeps a square, a circle or 45° lines;
  `[` and `]` change the size; M mirrors across the middle.
- Layers with visibility, opacity, order and merge down; animation frames with playback, fps and onion
  skin (the frame before in red, the frame after in green). A stroke never covers more than its opacity.
- **Save** writes `<name>.png` into the game's `assets/drawn/` (or `public/assets/drawn/` in a Vite game)
  and the editable `<name>.draw.json` beside it. With more than one frame it also writes
  `<name>.sheet.png` and `<name>.sheet.json`, a TexturePacker "JSON Hash" atlas that Phaser's
  `load.atlas` and PixiJS's `Assets.load` read, with the animation and the frame time in it.
- **Save & place** also puts the sprite into the running game. **Open** opens any picture of the game;
  a drawing made here comes back with its layers and frames.

On an HTML page, `pos` is an offset from where the layout puts the element, and the change is a CSS
rule found by the element's address, so it survives a re-render. The address is its place in the page,
so give an element an `id` or a `data-testid` if its place can change.

Not in 2D: a canvas the game draws by hand has no objects to list, so the Studio can only move the
canvas itself. The forge builds 3D assets only. Placement takes images only.

### The library

What a project already *has* — builder functions found in its code, model files, images — on
shelves with thumbnails, so the Engine window shows a game's own creatures and props and not only
what the Studio made. Every asset opens in the editor from its own game, with the arguments its
builder actually asks for. Compressed models are no obstacle: Draco is decoded on the way through.

---

## 7. What agents are told

Every capability above that an agent can reach is a **note in its system prompt**, and every note
has a switch and a measured token price, listed in Settings. Nothing is hidden, and nothing is on
that you did not agree to.

| Note | Default | What it buys |
|---|---|---|
| Code graph | **on** | Where a symbol is and what calls it, from the graph instead of grep |
| Blocked pages & search | **on** | A stealth fetch for sites that refuse robots, and a keyless web search |
| Build phases panel | **on** | The phase list beside the chat |
| Forge | **on** | Render asset code in a lit studio, with numbers and a reference |
| Mesh ops | **on** | The modelling library |
| 1M context | **on** | The default window for a **new** conversation, and tells the agent its window is a million tokens so it does not compact early. The chat box picks it per conversation (below) |
| Token economy | **on** | Claude sessions act on what is known, batch shell commands into one round trip, and hand delegated sweeps to the pinned Sonnet worker. Style only — reasoning is never capped |
| Memory | **on** | Off adds a note that memory is unavailable |
| Visual review | off | Contact sheets of the running game |
| Live game link | off | Question and change the running game |
| Studio generators | off | The 2D/3D generators, callable by curl |
| Auto-learn | off | Bank reusable patterns as skills while working |
| Blender kiln | off | The Blender MCP pipeline |
| Force plan mode | off | Start every conversation in plan mode |

**The context window belongs to the conversation.** Each request re-sends the whole conversation,
so its size is the cost. Pick the window in the chat box when a conversation starts; it keeps that
window for its whole life, and moving the switch in Settings never restarts a running chat (a
restart would write the whole conversation into the cache again).

| Chat box choice | Window | Compacts at | For |
|---|---|---|---|
| Use setting | 1M | **400k** (Settings → Prompt cache → Compact at) | ordinary work — about a third less context sent |
| 1M context — full window | 1M | where Claude Code decides (about 967k) | big jobs that need the whole window |
| 200k only | 200k | about 200k | small jobs |

Subagents run inside the same CLI process, so they share the conversation's compaction point. The
pinned `studio-sonnet` worker always has 200k (Sonnet 1M uses extra credits). If the Studio must
restart a session whose cache is still warm, and that costs $1 or more, the chat box asks first.

A **browser rule** is always sent and cannot be switched off: never kill every browser on the
machine. `taskkill /IM chrome.exe` takes out the user's browser and every other agent's too, so the
hook refuses it and says what to do instead.

**Long heredocs are moved to a file before they run.** On Windows the CLI cannot carry a long Bash
command intact: above about 8,000 characters most heredocs failed, and some wrote a file cut short
with no error. In bypass-permissions mode, the hook writes each quoted heredoc body (`<<'EOF'`) to a
temporary file and feeds it with `< file` — the same bytes, in a short command. Unquoted heredocs
are left alone, because bash expands them.

Notes that describe local tools **look before they speak** — Blender, `gltf-transform` and the
Hunyuan3D weights are discovered on the machine, and named as missing when they are missing. A tool
that is announced and then absent is worse than one never mentioned: the plan is built around it
before it fails.

---

## The asset pipeline

The original half, still here and still working. Pick a free/local model or a paid API **per
stage**, with live previews, progress %, ETA and current step.

| Stage | Free / local | Paid API |
|---|---|---|
| **2D image** | ComfyUI (SDXL, FLUX, **Qwen-Image 2.1**, **FLUX 3 Klein**), local Diffusers, **procedural (no key)** | Gemini Nano Banana 2.1 / Pro, MiniMax H3 Image, OpenAI `gpt-image-1` |
| **2D processing** | Background removal, upscale, sprite slicer, atlas pack, PNG→WebP | — |
| **3D generation** | TRELLIS / TRELLIS2, Hunyuan3D-2, **LATO.2 (clean low-poly, you set the vertex count)**, **procedural mesh (no key)** | Tripo, Meshy |
| **Texturing** | TRELLIS2 projection, Hunyuan paint | Tripo, Meshy |
| **Rigging** | Blender headless (auto-weights / Rigify), UniRig, **SkinTokens (local, skeleton + skin weights)** | Tripo auto-rig, Mixamo handoff |
| **Optimise** | `gltf-transform` (Draco + KTX2), web size budget | — |
| **QA** | Headless turntable render (montage PNG + GIF, no GPU) | — |

**Video:** MiniMax H3 runs locally in ComfyUI (tested on ComfyUI 0.48.0 and an RTX 3090). MiniMax
H3 Max (fal) and PixVerse are the paid options.

**Running now** (the status bar) lists the local servers and MCP helpers, their RAM, and a Stop for
each. **RTK** shortens test, build and git output before an agent reads it.

**LATO.2** (MIT, github.com/LoHhhha/LATO.2) makes a mesh the way an artist would: it places the
vertices first, at the count you ask for (200-5000), and then predicts which ones connect. The
result is a 2-10k triangle mesh with no decimation step, untextured. It runs natively on Windows in
its own environment (`python backend\install_lato2.py`, about 12 GB, no compiler; xformers takes
the place of flash-attn), about 50 s a model on an RTX 3090, and files itself in the Catalog.

**SkinTokens** (MIT, github.com/VAST-AI-Research/SkinTokens) is the successor of UniRig. One model
writes the whole rig of a mesh, the bones and the skin weights, and exports a rigged GLB. It needs
an NVIDIA GPU with 14 GB or more (an RTX 3090 is enough) and takes about 2 minutes a model. It runs
in its own environment (`python backend\install_skintokens.py`, about 10 GB, no compiler; PyTorch
SDPA takes the place of flash-attn). Its Blender helper listens on 127.0.0.1 only.

Every provider is swappable from a dropdown with a free⇄API toggle, and a **brand-new AI can be
added from Settings** (endpoint + templated request + response mapping — no code). Unavailable
providers say exactly what to do rather than failing quietly.

The **Catalog** stores every asset with its preview, tags, target game, provider + prompt + seed,
file info, cost, and a **commercial-use flag** — with a Dashboard warning when non-commercial
assets exist, so a monetised build stays clean. **Pipeline** chains stages in one click and
**Compare** runs two providers on the same input, side by side.

Keys live in the **OS credential manager**, never in a file in this repository.

---

## Install

Copy the folder anywhere and double-click **`Asset Studio.vbs`**. The first run installs
everything; every run after opens instantly and lives in the system tray.

`setup.ps1` is idempotent and self-healing, and can be run by hand at any time. It:

- installs **Python 3.12, Node LTS and Claude Code with winget** when they are missing;
- builds and *verifies* the backend venv — it refuses if any of the app's routers failed to
  register, because a router that quietly did not load leaves a whole window dead at runtime;
- installs the UI dependencies and builds the bundle;
- copies the bundled skills to `~/.claude/skills` (disabled by default);
- installs **graphify** into its own venv and wires the `/graphify` skill;
- installs the Codex CLI, and offers the optional local-AI pack.

Then re-enter your API keys in Settings — they live in the OS credential manager, which does not
travel with the folder.

**Check the installation.** [FEATURES.md](FEATURES.md) lists every feature, what it must do and
how to check it, with every route, page, setting and test suite of the code. It is built from the
code by `scripts/features/build.py`, again by a git hook on each commit, and again by GitHub
Actions on each push to `main`. Ask an agent in the Studio folder to *check this Studio against
FEATURES.md*: it runs `python scripts/features/verify.py` (programs, every route, the UI and the
smoke checks; `--tests all` adds every suite), then the steps in the app. What each feature must
do is written in [docs/features/checks.md](docs/features/checks.md).

**Prerequisites** are installed for you when winget is available; otherwise Python 3.10+ and
Node.js LTS by hand. **No Chrome needed** — Edge is used when Chrome is absent, and a headless
Chromium is fetched on a PC with neither. See
[READ ME - New PC Setup.txt](READ%20ME%20-%20New%20PC%20Setup.txt).

Run the pieces yourself if you prefer:

```powershell
cd backend  ; ./.venv/Scripts/python.exe -m asset_studio.main   # http://127.0.0.1:8777
cd frontend ; npm run dev                                       # http://localhost:5173
cd frontend ; npm run app                                       # Electron on the dev server
```

The tray icon gives you: open · open in browser · **allow access from my network (LAN)** ·
start when I log in · restart backend · quit.

---

## Under the hood

```
backend/asset_studio/     FastAPI app, job queue, WebSocket progress, SQLite catalog,
                          OS-keychain secrets, provider adapters, and one module per feature
  routers/                27 route groups — workspace, worktrees, git, live, engine, review,
                          mission, chat, terminal, skills, web, voice, workflows, …
  vendor/                 three.js loader modules, served rewritten to the project's own three
frontend/src/             React UI — pages/, components/, api/, store/
frontend/electron/        the shell: supervises the backend, restarts it, native notifications
skills/                   Claude skills shipped with the Studio (installed disabled)
data/                     settings, catalog.db, assets, transcripts, caches   (gitignored)
```

**Everything is local.** The backend binds `127.0.0.1` by default; LAN access is one tray click and
off until you ask. There is no account and no sign-in; telemetry is a switch that is **off by
default**, and nothing leaves the machine while it is off. `data/` — which holds your
keys' metadata, your transcripts and copies of your other projects — is git-ignored on purpose.

**The backend must never block.** Nothing slow runs on the asyncio loop, every request has a
deadline, polls cannot stack up on the connection pool, and Electron supervises the backend and
self-heals it. Unreadable JSON state is quarantined rather than lost.

### API and headless use

- Interactive docs: `http://127.0.0.1:8777/docs` · live events: `ws://127.0.0.1:8777/ws`
- **CLI**: `python -m asset_studio.cli` — providers, gen, agent, compare, qa, pipeline
- **MCP server**: `python -m asset_studio.mcp_server` — see [docs/MCP.md](docs/MCP.md)
- **Forge from the terminal**: `python backend/forge_cli.py asset.js --views 3q --numbers`

### Tests

No mocks where a real thing will do: real repos for git, the real three.js build for the editor,
the real engine builds for the scene adapters, a real blocking site for the fetcher.

```powershell
cd backend  ; foreach ($t in Get-ChildItem *_test.py) { ./.venv/Scripts/python.exe $t.Name }
cd frontend ; npm test
```

665 checks across 16 backend files · 504 across 8 frontend files. Anything that needs a fixture the
repository does not carry **skips and says so** rather than failing — a test that only passes at one
desk is a test nobody trusts.

### More

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
[docs/ADDING_PROVIDERS.md](docs/ADDING_PROVIDERS.md) ·
[docs/MCP.md](docs/MCP.md) ·
[docs/visual-review.md](docs/visual-review.md)

---

## Licensing of what you make

Asset Studio is your tooling. **The licence of generated content depends on the model or provider
you chose for it.** The Catalog tracks a `commercial_ok` flag per asset and the Dashboard warns
when non-commercial assets exist, so a monetised build can be kept clean — but always check each
provider's own terms before shipping.
