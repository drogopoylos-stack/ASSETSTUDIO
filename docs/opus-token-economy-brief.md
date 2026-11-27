# Token Economy Brief — Opus 5.5 in Asset Studio

**Addressed to:** the Opus agent reading this (you are being asked to set policy going forward).
**Written:** 2026-11-16, from a measurement pass over the user's own on-disk ledgers.
**Read this first:** §1–§4 are *measured facts* with provenance. §5 is the mechanics of a specific
decision the user asked about. §6 is the decision space — **the decisions are yours to make and
justify.** §7 are constraints you may not break. §8 is how to prove a change worked.

---

## 0. What the user asked

> "I have a feeling that my Opus agent burns too much tokens. I delegate too much of the work to
> other agents like GPT and DeepSeek and Antigravity and I mainly use Opus 5.5 x-high for UI and
> animations and my tokens are burning like crazy. Can you search why is that?"

Then, after seeing the findings:

> "I have Claude's 1M context open because I think it is better for large works that need a lot of
> time and context to get ready. But if a subagent fails and then rereads, that's bad for economy.
> So what could be the fix that allows me to use 1M context when I need to, and avoid the risk of
> burning unwanted credits? I understand that for minor or mediocre jobs I don't need it open."

The user's stated model of their own problem is **wrong**, and that matters for the policy you set.
They believe the leak is *outward* delegation (to GPT/DeepSeek/Antigravity). The measurements say
the leak is **inward**: Opus talking to itself, and Opus subagents.

---

## 1. Where the money actually went

### 1.1 Six-week turn ledger — `data/turns.jsonl`, 2026-10-02 → 2026-11-16

| engine | turns | tokens | cost |
|---|---|---|---|
| **claude-opus-5-5** | 1,748 | 52,179,701 | **$5,380.52** |
| claude-opus-5 | 38 | 644,225 | $234.60 |
| claude-fable-5-2 | 54 | 3,312,830 | $216.72 |
| claude-opus-5-5[1m] | 23 | 11,897 | $87.86 |
| claude-sonnet-5-5 | 9 | 13,246 | $5.48 |
| `default` (unattributed) | 4 | 68,767 | $9.50 |
| **DeepSeek (all variants)** | 98 | 3,987,160 | **$3.98** |
| gpt-6.1-sol | 261 | 120,416 | $0.00 |
| gpt-6-astra | 10 | 10,048 | $0.00 |
| gemini-3.8-flash-high | 1 | 2,312 | $0.00 |

**Everything that is not Claude totals $13.48.** Claude totals ~$5,925. Opus 5.5 alone is **90.6%**
of all spend and 99.8% of Claude spend.

> ### Finding 1
> **Outward delegation is not the problem.** The entire multi-vendor delegation strategy
> (GPT + DeepSeek + Gemini/Antigravity) cost about thirteen dollars over six weeks. Any policy
> aimed at "delegate more to cheap engines" is optimising a rounding error.

**Provenance caveat.** `turns.py:44-54` documents that these rows are derived from the CLI's
per-process *running total*, and that this read **2.34× high** before it was fixed. Treat the ledger
dollar figures as directional. The transcript arithmetic in §1.2 is the trustworthy number.

### 1.2 Transcript truth — 45,723 API calls, all `~/.claude/projects/**/*.jsonl`

Method: every assistant row carries the usage of its whole API call, repeated on each block line
(thinking / text / tool_use). Rows are therefore **deduped by `message.id`** exactly as
`asset_studio/agent_usage.py:1-21` specifies, then priced with `asset_studio/pricing.py`
(`tier_4_20_cr020` for Opus 5.5: $4 in / $20 out / $5 write-5m / $8 write-1h / $0.20 read).

Opus 5.5 **only** (`claude-opus-5-5`, excluding `claude-opus-5` and other opus ids):
**44,112 calls, $3,701.48.**

| what | tokens | cost | share |
|---|---|---|---|
| cache **read** — the conversation re-sent | 7,434,428,623 | $1,486.89 | **40.2%** |
| cache **write** — the conversation re-written | 192,274,823 | $1,284.81 | **34.7%** |
| **output** — actual thinking + writing + tool args | 46,471,240 | $929.42 | **25.1%** |
| input billed at the **uncached** rate | **89,063** | $0.36 | **0.0%** |

The four lines sum to $3,701.48 exactly. §1.3 and §1.4 use the same scope, so they reconcile.

**METHOD CAVEAT, raised by the review and correct (§9):** the bottom row is the API's
`input_tokens`, which is only the portion of the request billed at the full *uncached* input rate.
Content the model has not seen before can instead be delivered inside
`cache_creation_input_tokens`, so this row is **not** a measure of "tokens the model had never
seen". The defensible claim is the one that matters for cost: **the input billed at the uncached
rate across 44,112 calls was 89,063 tokens.** That is 0.001% of the tokens that crossed the wire
(one part in ~86,000),
and it is why the bill is not about new information.

> ### Finding 2
> **75% of Opus spend is moving the conversation to and from the API, not producing work:**
> cache reads 40.2% + cache writes 34.7%, against 25.1% of actual output. The CLI is stateless per
> request: every round trip re-sends the entire conversation, all earlier thinking included. The
> lever is therefore the **number and size of round trips**, not the size of any one command.

**Price of one Opus round trip**, regardless of how trivial the command is:

| | context (in + read + write) | cost |
|---|---|---|
| median | 118,814 tokens | $0.050 |
| p90 | 407,335 tokens | $0.159 |
| max | 966,673 tokens | — |

**Request-size distribution (Opus):**

| context | calls | share |
|---|---|---|
| 0–50k | 2,589 | 5.8% |
| 50–100k | 14,206 | 31.9% |
| 100–200k | 20,064 | 45.0% |
| 200–400k | 3,137 | 7.0% |
| 400–700k | 2,988 | 6.7% |
| 700k+ | 1,569 | 3.5% |

**Snapshot note.** This distribution was taken a few minutes before the cost tables and its rows
total **44,553**, against the **44,112** Opus 5.5 calls in §1.2. The difference is transcripts
written while this analysis was running — the ledger grows continuously. Every other figure in §1
is on the 44,112-call snapshot, which the second review reproduced exactly (it re-derived
44,112 / $3,701.48 / 34,362 / 33,301 / 945 from the transcripts independently). Re-run the scripts
in §8 to refresh the whole set; do not compare a distribution from one run against costs from
another.

### 1.3 What the money bought, by tool

Cost attributed to the call that invoked the tool (`cost ÷ number of tool_use blocks in that call`).
Tool blocks are merged by `tool_use` id across every transcript line of one API call — the first
version of the script replaced the whole record and lost them, undercounting Bash by ~2,300
(see §9).

| tool | calls | cost | per call | share |
|---|---|---|---|---|
| **Bash** | 34,362 | **$2,449.86** | $0.071 | **66.2%** |
| Read | 11,272 | $493.97 | $0.044 | 13.3% |
| Write | 2,746 | $303.43 | $0.110 | 8.2% |
| Edit | 2,173 | $75.74 | $0.035 | 2.0% |
| PowerShell | 910 | $66.69 | $0.073 | 1.8% |
| Grep | 990 | $56.43 | $0.057 | 1.5% |
| ToolSearch | 280 | $17.74 | $0.063 | 0.5% |
| Agent | 147 | $17.33 | $0.118 | 0.5% |
| Skill | 27 | $12.22 | $0.453 | 0.3% |
| WebFetch / WebSearch | 222 | $5.07 | ~$0.02 | 0.1% |

By kind: tool action $3,563.56 (96.3%), no-tool deliberation/answer $137.92 (3.7%).

**IMPORTANT QUALIFICATION, raised by the review and correct (§9).** A "call" here is an API
round trip, and **one round trip can carry several tool calls in parallel** — Anthropic's parallel
tool use. Batching several calls that would already have gone out together therefore saves nothing.
Measured, so the claim is not taken on faith:

- round trips containing a Bash call: **33,301**
- of those, round trips carrying **more than one** Bash call: **945** (max 5)

So ~97% of Bash round trips ran exactly one command, and the 3% that ran several were already
parallel. **Batching helps the sequential probing, which is almost all of it** — it is not a claim
that every command is its own round trip.

> **Do not read 96.3% "tool action" as "the tools are expensive."** It means the cost lands on the
> assistant message that *calls* a tool, because that message carries the whole context. A `curl`
> and a complex `Edit` cost the same $0.05–$0.16. The tool is free; the conversation attached to it
> is not.

### 1.4 Main thread vs subagents (Opus only)

Opus 5.5 only, same scope as §1.2 (the two lines sum to $3,701.48):

| | calls | cost |
|---|---|---|
| main thread | 25,138 | $2,303.12 |
| **subagent** | **18,974** | **$1,398.36** |

- Subagents are **43% of Opus 5.5 calls** and **38% of Opus 5.5 spend.**
- **128 distinct workers. 28 workers (22%) passed 200k context; those alone cost $482.15.**
- Top worker: **$64.43 across 416 calls, peak context 881,914**.
- A subagent's prompt cache lives **5 minutes** (the main session's lives 1 hour).

> ### Finding 3
> A large share of "delegation" is delegation **to more Opus**. Each worker opens a *second* full
> conversation that is re-sent on every one of its calls, and its report is then folded back into a
> parent that is already at 400k+. Two conversations instead of one.

### 1.5 Cache re-writes

| threshold on `cache_creation_input_tokens` | calls | cost | share of Opus |
|---|---|---|---|
| ≥ 100,000 (whole conversation re-written) | 178 | $407.15 | 11% |
| ≥ 300,000 | 74 | $296.69 | 8% |
| ≥ 600,000 | 22 | $133.73 | 4% |

Largest: 940,211 / 909,578 / 904,995 / 899,953 / 880,030 (one of them a subagent).

`cache_guard.py:1-29` documents the three measured causes: **(1)** the 1-hour cache expiring during
idle (16 occurrences, ~$84/week on the KAPOW session), **(2)** a new CLI build moving the request
prefix, **(3)** old screenshots being stripped from history (`read_shrink.py`).

### 1.6 Effort — the thing the user blamed is nearly innocent

Opus 5.5 by effort (turn ledger):

| effort | turns | cost | per turn |
|---|---|---|---|
| high | 1,104 | $3,396.66 | **$3.08** |
| xhigh | 495 | $1,720.15 | **$3.48** |
| medium | 124 | $174.85 | $1.41 |
| ultracode | 5 | $59.21 | **$11.84** |
| default | 20 | $29.65 | $1.48 |

> ### Finding 4
> **xhigh costs only ~13% more per turn than high.** Downgrading effort is not a meaningful lever.
> (Exception worth a look: 5 turns tagged `ultracode` at $11.84/turn = $59.)

---

## 2. Root causes

**RC1 — The round trip is the unit of cost, and there are 44,112 of them.**
34,362 of the tool calls are Bash. A single command costs $0.04–$0.16 because it re-sends the
conversation. (945 round trips already carried several parallel Bash calls, so batching targets the
other ~97% — see §1.3.)

**RC2 — The context ceiling is effectively unlimited per session.**
`cc_1m = true` (config.py:206) plus `cc_compact_window = 0` (config.py:225) means the session runs
to the CLI's own threshold, **about 967k on a 1M window**. Median request is already 119k; 10.2% of
calls are ≥400k.

**RC3 — Subagents inherit Opus, and cheap routing is opt-in only.**
`_STUDIO_SUBAGENTS["studio-sonnet"]` exists (cc_session.py:173-183) pinned to `claude-sonnet-5-5` —
half the input price and half the cache-read price of Opus 5.5 (`tier_2_10_cr010`, read $0.10 vs
$0.20). But its description reads:

> "Sonnet 5.5 worker. **Use only when the user asks to delegate a task to Sonnet.**"

and the routing note (`cc_session.py:184-191`) says *"Use this worker only when requested."*
**Nothing routes to it automatically.** Every default fan-out is Opus: 18,974 subagent calls,
$1,398.36.

**RC4 — Cache-write storms still get through.**
$407 (11%) on 178 calls that re-wrote ≥100k tokens. The guard (`cc_cache_guard: true`) is on and is
working, but it cannot prevent expiry, build changes, or image stripping. Subagents are the worst
exposed because their TTL is 5 minutes: one Bash call over 4 minutes makes the next request rewrite
the whole subagent context at ~25× the read price. `cc_session.py:1611-1626` records the measurement:
18 Opus subagents, **$19.40 of $28 lost to expiry**, the largest rewrites following single `Bash`
calls that waited 5–6.5 minutes.

**RC5 — The token-efficiency directive never reaches an Opus session.**

- `cc_fable_efficient = false` on this machine.
- `_fable_efficiency_note()` (cc_session.py:1696-1708) is **only injected when the session model is
  Fable**. The user runs Opus. So the "act, don't re-derive / route subagents to the cheapest model"
  directive is dead code for this user.
- The `ai-token-routing` skill is `disable-model-invocation: true`, so it cannot auto-load.
- Result: the Opus agent has **no standing instruction at all** about round-trip economy.

**Positive settings already correct (do not "fix" these):** `cc_phases=false` (the phase reminder
was ~10k tokens per reminder at 554 finished tasks), `cc_memory=false`, `cc_autolearn=false`,
`cc_graphify=true` (the codebase calls re-discovery the #1 token sink on code projects),
`cc_image_shrink=true`, `cc_cache_guard=true`.

---

## 3. What is NOT the cause (drop these from consideration)

1. **Delegating to GPT / DeepSeek / Antigravity.** $13.48 total. Free. Keep doing it.
2. **xhigh effort.** ~13% per turn over high.
3. **The user's Opus model choice for UI and animation.** The model is not the leak; the *shape of
   the session* is. Correct model, wrong working pattern.
4. **The subagent count alone.** 128 workers cost $1,398.36 — significant, but the main thread cost
   $2,353 doing ordinary Bash loops.
5. **"1M context enabled" by itself.** See §4 — on Opus/Max the 1M window costs nothing extra.

---

## 4. The 1M-context question, answered from the code

The user asked: *how do I use 1M when I need it without burning credits?*

### 4.1 Enabling 1M is not what costs money

- Opus 1M is **included on Max/Team/Enterprise at no extra cost** (config.py:203-205; the bundled
  `claude-code-1m-context` skill confirms). The Studio auto-appends `[1m]` to *any* Opus model when
  `cc_1m` is true — `_apply_1m()` at cc_session.py:1711-1726.
- Sonnet 1M **does** cost usage credits, which is why only Opus is auto-upgraded.
- **1M is a ceiling, not a charge.** An empty conversation on a 1M window costs the same as an empty
  conversation on a 200k window.

**VERIFIED ON THIS MACHINE — the unit being burned is QUOTA, not dollars.**
`data/usage_cache.json` (source: api, live):

```json
{"plan": "Max",
 "session":  {"percent": 77.0, "resets_at": "2026-11-16T19:30:00Z"},
 "weekly_all": {"percent": 58.0, "resets_at": "2026-11-19T11:00:00Z"},
 "Fable week": {"percent": 7.0},
 "extra_usage": {"enabled": false, "used_credits": null, "monthly_limit": null}}
```

Two consequences that reshape the user's question:

1. **`extra_usage.enabled: false` — there are no credits to burn.** The user cannot be
   surprise-billed for overage; when the Max windows fill, work is *blocked*, not charged. So the
   real risk is **being locked out mid-task** (the 5-hour session window is already at **77%**),
   not "burning unwanted credits." The dollar figures in this brief remain the correct *relative*
   measure — they are the best available proxy for what consumes quota fastest — but they are not
   a bill.
2. **Serving quota is plan-wide, not per-project.** Anything that reduces per-request context
   (D1, D2, D4, D5) buys back session and weekly headroom, which is the resource that actually
   stops work.

This also means **D2′ must be answered with quota in mind**: the goal is not "spend less money", it
is "finish the same work inside the 5-hour and weekly windows."

> **Therefore the risk is not "having 1M on." The risk is letting a conversation actually grow into
> it, because every request then re-reads whatever is in there.**

### 4.2 The dial that actually controls this

`cc_compact_window` → `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (cc_session.py:3186-3194, floor 50,000,
applied at launch). `config.py:222-225` states the tradeoff in the Studio's own words:

> "0 = the CLI's own threshold (about 967k on a 1M window). A smaller window costs memory of the
> conversation and saves the cache reads of a huge context on every request."

`cc_session.py:1826-1836` adds the operational reason this matters:

> "every request re-reads the whole conversation, the thinking of every earlier turn included […]
> an UNRELATED task carried on in a 700k-token conversation pays to read 700k tokens of another job
> on every step. Measured on KAPOW, 2026-11-12: **a request read 735k tokens on average.**"

So the honest framing is a **fidelity-vs-cost curve**, and the user must pick a point on it:

| `cc_compact_window` | behaviour | cost |
|---|---|---|
| 0 (today) | sessions hold up to ~967k verbatim; compaction is rare | highest per-request read; full fidelity |
| 300–400k | compacts well before the wall | ~⅓ the steady-state read; lossy sooner |
| off + `cc_1m=false` | 200k window | cheapest; requires a fresh conversation to switch |

#### How to set it (verified in the UI)

**Settings → "Prompt cache" → "Compact at"** (`frontend/src/pages/Settings.tsx:955-968`). The dropdown
offers exactly four values (`COMPACT_WINDOWS`, Settings.tsx:889-892):

| label | value |
|---|---|
| CLI default (about 967k on a 1M window) | `0` ← **current setting** |
| 600k tokens | `600000` |
| **400k tokens** | `400000` ← recommended first step |
| 300k tokens | `300000` |

The panel's own copy states the tradeoff in the same terms as §1.2:

> "Each request reads the whole conversation from the cache: 800k tokens cost about $0.16 a request
> on Opus 5.5, 200k about $0.04. A smaller window keeps every request and every lost cache cheaper,
> and the agent remembers less detail after each compaction. **Applies to sessions started after the
> change.**"

**THIS IS THE SAFE KNOB — it does not force a respawn.** `cc_compact_window` is deliberately *not* in
`_note_sig()` (cc_session.py:3186-3188):

> "Not in the signature on purpose: it changes no prompt text, so it rides the next natural start
> instead of forcing one."

Unlike `cc_1m` (§4.3), changing it costs nothing on a live session — the running conversation keeps
its old threshold until it restarts naturally. **This is the difference between the safe dial and the
dangerous one, and it should be stated plainly when advising the user.**

**Sequence:** set 400k → `/clear` (or start a new conversation) to pick it up → measure a week with
§8 → drop to 300k only if the weekly window still runs hot.

### 4.3 THE CRITICAL RULE — never toggle 1M mid-conversation

This is the real mechanism behind the user's "risk of burning unwanted credits" worry — and it is
real, though what it burns is **Max plan quota** (§4.1), not money:

1. `[1m]` changes the **model id** passed to `--model` (`claude-opus-5-5` →
   `claude-opus-5-5[1m]`).
2. **Prompt caches are model-scoped.** The bundled `ai-token-routing` skill, §"Mechanics that decide
   real spend": *"Model switches are cache resets — flipping opus↔fable mid-conversation re-reads the
   whole context at full price. Pick the model per session and stay on it."*
3. `cc_1m` is listed in `_note_sig()` (cc_session.py:4158-4160), so changing it **forces a session
   respawn**. `cc_session.py:4161-4168` explains exactly why that is expensive:

   > "a respawn re-sends the whole conversation under a NEW request prefix, which is the cache READ
   > at ~0.1x turning into a cache WRITE at ~1.25x, and on a long session that one line costs more
   > than every token the note could ever save."

**Consequence: flipping the 1M toggle in the middle of an 800k-token conversation costs roughly
$6.50 for the next single request** (800k × $8/M write-1h). Flipping it back costs it again.

There is a documented precedent for getting this wrong: the BOOST feature was deliberately removed
from `_note_sig()` for exactly this reason.

> **Policy shape that follows: the 1M decision must be made at the start of a conversation, per
> conversation, and then left alone.** A per-conversation (not global) control is the safe shape.
> A global toggle flipped mid-work is the dangerous shape.

### 4.4 The subagent-failure risk is a *different* mechanism

The user conflates two things. 1M is about the parent's ceiling. Subagent re-reading is about the
**5-minute subagent TTL** (cc_session.py:1611-1626):

- A subagent that fails after 200k+ of work, and is then retried, starts a **cold context**: the
  retry re-writes everything it had read, at write price.
- A subagent that runs one command longer than ~4 minutes has already lost its cache; its very next
  request is a full rewrite.
- 28 workers crossed 200k; those cost $482.15.

**Fixes available (for the policy decision):**
- Bound subagent scope hard — exact files/seams, never "explore the repo".
- Never let a worker accumulate past ~150k; if it needs to, it has the wrong scope.
- The 4-minute rule already ships in subagent prompts (`_subagent_cache_note`): background long jobs,
  poll with checks that return inside 4 minutes.
- **Retry policy:** a failed worker must be re-scoped and restarted small, never resumed cold at
  200k.
- Cap fan-out width; N agents × own context, all re-sent.
- The `ai-token-routing` skill's own rule: *any agent report over 15 lines goes to a FILE*; the agent
  returns verdict + path + surprises only.

---

### 4.5 The real fix for "requests failed and the work didn't progress"

The user explained their own past decision: *"I assume I made that policy because some dash requests
failed and the work didn't progress."* They opened the 1M window so a failed run would not throw away
accumulated work. **The 1M window was never the mechanism protecting that work**, and paying for it
permanently is the wrong trade. Three different jobs are being served by one setting:

| job | correct mechanism | what it is NOT |
|---|---|---|
| Working memory for the current reasoning step | the context window, sized to the task | not a backup system |
| Recovering the FILES after a failed run | **checkpoints** (already automatic, already populated) | not the conversation |
| Resuming the NARRATIVE cheaply | a short handoff/STATUS file the agent keeps current | not a 900k transcript |

**Checkpoints already exist, are automatic, and are populated — verified:**
`checkpoints.py:1-19` — a snapshot is taken **before every agent turn** and on demand, for **every
engine**, stored gzipped under `data/checkpoints/<project_id>/`; `_KEEP = 12` per engine,
`_KEEP_TOTAL = 48`; with `diff` and **non-destructive** `restore` (it overwrites captured files but
never deletes what the agent created). `cc_session.py:4590-4597` fires it on a thread so a checkpoint
that cannot be taken never refuses the turn. REST endpoints exist at
`routers/mission.py:319-359` and there is a panel.

Measured on this machine: **`g--KAPOW` 6,212 checkpoint files / 23.3 MB; `d--Asset-Studio` 1,924
files / 13.0 MB.** The recovery path is real and already being used.

**And a failed request does not destroy the conversation anyway.** The Studio keeps the session and
resumes it: it stops an idle process after 15 minutes and resumes it on the next message, with
per-process log checkpoints (`_reg_checkpoint`, cc_session.py:3701-3712) so a backend restart picks
up where it stopped. 1M protects against *compaction* losing detail — a different failure from a
*failed request*.

#### The dashboard may have caused the misdiagnosis

`ledger_repair.py:165-183` documents a second leak found 2026-11-12: a `result` with no tokens and no
message **did no work**, but a process the Studio did not watch from its start (adopted after a
backend restart, or resumed from a restored figure) had its *whole previous total* banked as one
turn, because the delta was taken against a high-water mark of 0. On this machine that produced:

```
.ledger-phantoms-dropped:  {"rows": 45, "removed": 373.58, ...}
turns.jsonl.bak-202613…:    50 no-work rows = $373.58   (one KAPOW row = $58.74)
```

**45 turns were displayed as "did nothing, cost money."** If the decision to open 1M was driven by
reading those rows on the Dashboard, it was driven by an accounting bug — and that bug is already
fixed (`cc_session` no longer banks such a result; the old rows were removed). Before changing any
policy for this reason, confirm the failure mode is real in `data/backend.log`, not just visible in
the ledger.

#### The pattern that gets both: accumulate cheaply, execute small

For "large works that need a lot of time and context to get **ready**", the expensive way is to
accumulate 900k of exploration inside the Opus thread. The efficient way:

1. **Prepare in a disposable conversation** — a Sonnet (or DeepSeek) subagent, or a separate cheap
   session — where the context can be thrown away.
2. **Write the conclusions to a file**, per the bundled skill's rule: any report over 15 lines goes
   to a FILE; the agent returns verdict + path + surprises (`ai-token-routing` SKILL.md:38-39).
3. **Execute in a fresh Opus conversation** seeded from that file (a few thousand tokens, not 900k).
4. Keep a short `STATUS.md` / handoff file current at each milestone, so **compaction stops being
   scary** — if progress lives in files, a summary is sufficient.
5. On failure: **re-scope and restart small.** Never resume a failed worker cold at 200k.

> The principle: **make progress durable in the filesystem, then the context window is free to be
> small.** That is the answer to the user's dilemma — they bought durability with context size when
> the Studio already sells it with checkpoints.

`cc_phases` is currently **off**. It would give a durable task list the agent maintains, but
`config.py:276-280` warns the CLI repeats the whole task list in a reminder every few tool calls, and
one session reached ~10k tokens per reminder. If you turn it on, `cc_phase_archive: true` (already on)
is what keeps that bounded — decide with that tradeoff stated.

## 5. `/clear` — what it actually does

Confirmed from the Studio's own builtin slash-command table, `mission.py:2277`:

```
("/clear", "Clear the conversation history")
```

and from the Codex equivalent, `codex_app.py:1649-1650`:

> "/clear: the next message starts a fresh Codex thread; the old one stays in the list."

**Answer: yes — `/clear` resets the context.** The next message starts from an empty conversation
(plus standing overhead: system prompt, `CLAUDE.md`, injected notes). Practically:

| | what it does | cost |
|---|---|---|
| `/clear` | drops the conversation to ~0 | the *next* turn writes a tiny prompt — cheap |
| `/compact` | summarises, keeps a summary | costs a summarisation pass over the full context, then reduces the per-turn read |
| doing nothing | keeps everything | every turn re-reads everything |

Notes that matter for policy:
- `/clear` does **not** lower the context *window* (the `[1m]` selection is launch config, not
  conversation state). It empties the conversation, which costs nothing.
- `/clear` does **not** refund credits already spent, and does **not** delete the transcript — the
  old conversation stays in the picker and is resumable.
- `/clear` is therefore the **cheapest and most complete** way to stop paying for a big context, and
  strictly better than `/compact` when the remaining context is genuinely not needed.
- The Studio already coaches the model on this (`cc_session.py:1826-1836`): do not nag about
  `/clear` mid-task; recommend a fresh conversation **only when the user turns to an unrelated
  task** — "every request re-reads this whole conversation" — and let the user decide.

**Recommended operating habit for the user:** when switching to an unrelated job, `/clear` first.
One clean conversation per task is the single easiest saving available and requires no setting change.

---

## 6. Decisions requested from you (Opus)

For each: choose, justify, and state the expected saving and the risk accepted. Numbers are the
measured baseline from §1.

### D1 — What is the standing round-trip policy for Bash?
*Baseline: 34,362 calls, $2,449.86, 66.2% of Opus spend.*
**Options:** (a) add a standing note telling the agent to batch commands into one script per step;
(b) leave behaviour alone and only fix the ceiling; (c) both. **Consider:** a note costs ~50–100
tokens per turn and rides the system prompt — cheap relative to a $2,617 line. Note also that
`cc_phases`-style notes are already paid for, so there is precedent for a short directive.

### D2 — Should `cc_compact_window` stay 0?
*Baseline: median 119k, p90 407k, max 967k; reads are 40% of spend.*
**Options:** (a) keep 0 and accept the read cost for fidelity; (b) set 300k; (c) set 400k;
(d) make it per-project. **Consider:** this is the highest-leverage single number, and it is the
user's explicit worry. Recommend a value and say what breaks.

### D3 — Should the Opus session get a token-efficiency directive at all?
*Baseline: RC5 — it currently gets none; `cc_fable_efficient` is Fable-only.*
**Options:** (a) generalise `_fable_efficiency_note` to Opus; (b) write an Opus-specific note;
(c) leave it and rely on settings only. **Consider:** the Fable note was written to not cap
reasoning. Whatever you propose must respect that.

### D4 — Should `studio-sonnet` become the default for scoped work?
*Baseline: 18,974 Opus subagent calls, $1,398.36; 128 workers, 28 past 200k.*
**Options:** (a) rewrite its description so scoped/verifiable work routes there automatically;
(b) leave opt-in and instead cap subagent scope/context; (c) both. **Consider:** the Studio's own
`ai-token-routing` skill says retrieval/verification fan-outs belong on Sonnet and judgment work
stays on the lead. Also note the note text already ships in the Opus prompt.

### D5 — What is the subagent retry/failure policy?
*Baseline: RC4 — 5-minute TTL, $19.40 of $28 lost to expiry in one measured window.*
**Decide:** what the agent must do when a worker fails or a command runs long. Be concrete enough to
be checkable.

### D6 — Per-conversation 1M control, or global?
*Baseline: `cc_1m` is global and lives in `_note_sig()`, so changing it forces a respawn (§4.3).*
**Options:** (a) keep global and instruct the user to set it before starting work; (b) add a
per-conversation choice so the launch happens once, correctly; (c) keep global but make the Studio
refuse/warn on a mid-conversation change. **Consider:** the user wants 1M "when needed" — a global
toggle is the wrong shape for that want.

### D7 — Should the Studio warn before an expensive respawn?
*Baseline: a mid-session 1M flip or note-signature change respawns and re-writes the conversation.*
**Decide:** whether to surface the cost ("this will re-write ~800k tokens ≈ $6.50") before doing it.

---

## 7. Constraints — do not break these

1. **Never force a respawn to deliver a note.** `cc_session.py:4161-4168` is a scar: delivering a
   habits-only note cost more than the note could ever save. Any new note must ride a *natural*
   respawn (new conversation, model change, idle reap) or be injected without changing `_note_sig()`.
2. **The cache guard stays on.** `cc_cache_guard: true`. It is already preventing measured losses.
3. **Do not cap reasoning power to save tokens.** The stated invariant of the bundled
   `ai-token-routing` skill: *"Token savings come from removing WASTE […], NEVER from downgrading
   judgment work."* Effort (xhigh) is only ~13%/turn anyway — it is not the target.
4. **Do not remove `cc_graphify`.** Re-discovery is called the #1 token sink on code projects, and
   this workspace has a live code graph.
5. **Opus 1M is free on Max.** Do not "save money" by disabling it globally; the cost is in fill, not
   in the window.
6. **Windows command-line ceiling.** `cc_session.py:1840-1844`: every note rides one 32,767-character
   command line. A new note competes for that budget — keep it short.

---

## 8. How to verify a change actually worked

Re-run the two scripts (they reproduce §1.2–§1.4):

```
& 'D:\Asset Studio\backend\.venv\Scripts\python.exe' 'D:\Asset Studio\tmp\opus_burn_analysis.py'
& 'D:\Asset Studio\backend\.venv\Scripts\python.exe' 'D:\Asset Studio\tmp\opus_burn_tools.py'
```

**Metrics to move, and the baseline to beat:**

| metric | baseline | target |
|---|---|---|
| median Opus request context | 118,814 | ↓ depends on D2 |
| p90 Opus request context | 407,335 | ↓ depends on D2 |
| Opus calls ≥400k context | 10.2% | ↓ |
| Bash calls | 34,362 | ↓ depends on D1 |
| Opus cache-write cost | $1,281 (35%) | ↓ depends on D4/D5 |
| Opus subagent calls | 18,974 (43%) | ↓ depends on D4 |
| calls writing ≥100k cache | 178 ($407) | ↓ |
| cost per Opus round trip | $0.050 median | ↓ |

Also available in-product: `/cost` (session cost) and `/context` (window fill), and the Studio's
Dashboard cost-anatomy panel (`cost_breakdown.py`, `for_project()`).

**A caution about the in-product numbers:** `turns.py:44-54` and `cost_breakdown.py:15-19` disagree
by design — one prices the CLI's per-process running total (which read **2.34× high** historically),
the other prices the transcript's own token counts. Use the transcript arithmetic for decisions.

---

## 9. Open questions for the user (do not guess — ask)

1. ~~Is the plan Max/Team (Opus 1M free) or Pro (1M consumes usage credits)?~~
   **RESOLVED: Max, and `extra_usage` is disabled.** Opus 1M is free; the binding constraint is the
   plan-wide 5-hour and weekly quota (§4.1). Do not re-open this unless `usage_cache.json` changes.
2. Which project should the first trial run in? `G--KAPOW` is $2,745 of the six-week Opus spend and
   is the obvious pilot.
3. What are the 5 `ultracode` turns ($59.21, $11.84/turn)? Unidentified and anomalous.
4. Is per-request *latency* (median context 119k) acceptable to trade against cost, or is speed the
   real constraint?

---

### Appendix — evidence map

| claim | source |
|---|---|
| ledger totals, effort split, projects | `D:\Asset Studio\data\turns.jsonl` |
| dedupe-by-message-id rule | `backend\asset_studio\agent_usage.py:1-21` |
| Opus 5.5 rates | `backend\asset_studio\pricing.py:35-37` |
| cache expiry / TTL / rewrite losses | `backend\asset_studio\cache_guard.py:1-29` |
| subagent 5-min TTL, $19.40/$28 measurement | `backend\asset_studio\cc_session.py:1611-1626` |
| `studio-sonnet` is opt-in only | `backend\asset_studio\cc_session.py:173-191` |
| efficiency note is Fable-only | `backend\asset_studio\cc_session.py:1696-1708` |
| `[1m]` application | `backend\asset_studio\cc_session.py:1711-1726` |
| 1M is free on Opus/Max, plan gating | `backend\asset_studio\config.py:203-206` |
| compact window tradeoff, verbatim | `backend\asset_studio\config.py:222-225` |
| compact window wiring + floor | `backend\asset_studio\cc_session.py:3186-3194` |
| `cc_1m` forces respawn; BOOST scar | `backend\asset_studio\cc_session.py:4145-4172` |
| model switches reset the cache | `skills\ai-token-routing\SKILL.md:35-36` |
| routing table & non-negotiable invariant | `skills\ai-token-routing\SKILL.md:16-28` |
| `/clear` semantics | `backend\asset_studio\mission.py:2277`, `codex_app.py:1649-1650` |
| "every request re-reads…735k avg" | `backend\asset_studio\cc_session.py:1826-1836` |
| analysis scripts | `tmp\opus_burn_analysis.py`, `tmp\opus_burn_tools.py` |

---

## Appendix B — Independent review and corrections (2026-11-16)

The first implementation of D1/D3/D5 was reviewed by **gpt-6.1-sol** (Codex CLI 0.166.0,
`-s read-only`, no writes possible) against the isolated patch `tmp/my_changes_only.diff`.
**It was rejected, and it was right.** Findings, and what was done:

| # | severity | finding | action taken |
|---|---|---|---|
| 1 | **major** | *"retry once; if it fails again, report and stop"* ends productive debugging — a worker that fixes one error and finds another must stop. Violates the project invariant (`ai-token-routing/SKILL.md:17`: savings must never come from downgrading judgment work). | Rewritten: forbids the **unchanged** repeat, explicitly permits a retry after a real change, and leaves the judgment with the worker. No attempt cap. |
| 2 | **major** | *"stay under about 150k tokens"* truncates a correctly-scoped investigation and returns partial work. | Rewritten as a **report-and-let-the-parent-decide** trigger with an explicit escape: keep going if the task genuinely needs the material. No hard cap. |
| 3 | minor | `x in model` matches substrings: `octopus` and `vendor/non-claude-model` were included, the bare `haiku` alias excluded. A Kimi session on `model="default"` received the Claude note because the call sites lacked the alternate-engine guard the subagent note has. | Matcher rewritten to a token-boundary regex plus explicit alias set; `not mission.alt_prefix(project_id)` added to both call sites. 29 gating cases now pass, including every case the review named. |
| 4 | minor | The running backend still served the old catalog (`Fable token efficiency`, 163 tokens) — code edits are not live without a restart. | Backend restarted; `GET /api/settings/agent-notes` re-checked. |
| 5 | nit | `plugins.py` label (`Token-efficiency directive`) disagreed with the catalog's (`Token economy`). | Aligned to **Token economy** in all three mirrors. |
| 6 | nit | The brief referenced `_fable_efficiency_note` at lines 204/504. | Correct — those describe the *baseline* being fixed, not a live reference. Left as history. |
| 7 | **method** | `input_tokens` is only the uncached portion; it is **not** "tokens the model had never seen". | §1.2 reworded to "input billed at the uncached rate", with the caveat stated. |
| 8 | **method** | Parallel tool calls share one round trip, so "every command re-sends the conversation" is too absolute. Review measured 1,001 such round trips; the corrected audit says 945 of 33,301 Bash round trips. | §1.3 now states the measurement; the claim is scoped to sequential probing (~97%). |
| 9 | **method** | `tmp/opus_burn_tools.py` replaced the whole record during dedup, dropping that call's other tool blocks (Bash undercounted ~2,300). | Script fixed to merge tool blocks by `tool_use` id; all §1 figures re-derived. |
| 10 | **method** | The tools script selected any model containing `opus`, mixing 539 `claude-opus-5` calls into "Opus 5.5" totals. | Filter narrowed to `claude-opus-5-5`; §1.2/§1.4 now reconcile to $3,701.48 exactly. |

**Residual limits the review named, which stand as limits of this brief:**
- No controlled before/after workload proves the change saves money **or** leaves quality unchanged.
  The savings case is arithmetic; the quality case rests on the invariant being respected (items
  1–2 above are what that required).
- The 150k / 4-minute figures are *cost* thresholds; nothing establishes that work beyond them was
  waste. That is why the note now asks the worker to justify continuing rather than forbidding it.
- A stored `cc_compact_window` does not change the environment of **already-running** CLI
  processes; it applies to sessions started afterwards.
- The one-shot (non-streaming) path does not receive the subagent-cache note or this compact-window
  environment variable. Pre-existing, unchanged by this work, and worth a decision later.

---

## 10. Decisions taken (2026-11-16)

§6 asked for a choice, a justification, an expected saving and an accepted risk. These are the
answers, with the state of each one. §6 is left above as the decision space it was decided from.

### D1 — Bash round-trip policy → **(c) both**: a standing note, aimed at the sequential commands
**Saving:** the lever is the number of round trips. 33,301 round trips carried a Bash call and 945
of those already carried several in parallel, so ~97% of Bash round trips were sequential — one
command, one full re-send. **Risk accepted:** none to quality; the directive is explicitly
style-only and says so in its own text. **Cost:** 262 tokens a turn, which is why the note is a
directive and not a lecture. **State:** shipped and reviewed (Appendix B, pass 4).

### D2 — `cc_compact_window` → **400000** (was 0, the CLI's ~967k)
**Saving, measured:** over 44,178 Opus 5.5 calls (2026-10-09..11-17, 233 transcripts), capping at
400k removes 1,033,770,222 tokens from the tail — **$206.75 naive, $170.30 conservative** at the
$0.20/M cache-read rate, **85.6% of it main-thread**. 99.9% of the excess sits in the top decile of
calls, so it fires on 4,557 calls (10.3%) across 11 of 38 main sessions and leaves the dense
100k–200k ordinary-call mass untouched.
**Why not 200k:** it saves more on paper ($448.83) but lands in the densest band of the
distribution, and the figure excludes what each *extra* compaction costs — the summary is generated
as output at $20/M and the retained context is re-written at $5/M. The bundled `ai-token-routing`
skill's own rule is *"don't compact early"*; 400k is 40% of a 1M window and is not early, 200k is
20% and is.
**Risk accepted:** the saving is a **ceiling**, not a net figure. Compaction overhead is excluded
and scales with frequency; detail is lost past 400k; and every figure is counterfactual, since max
observed context is 966,673 and zero conversations peaked above 967k — today's threshold is already
binding. **State:** shipped, read at launch only, deliberately NOT in `_note_sig()` (it changes no
prompt text, so it rides the next natural start instead of forcing a respawn).

### D3 — Efficiency directive → **(a) generalise it**, with an identity-based matcher
Was Fable-only (`cc_fable_efficient`), which had it backwards: the measured burn is Opus, and Opus
never heard the note. Now every Claude tier gets it, matched on **model identity** — an exact alias
set or an `claude-`-shaped id — never a substring, with the `[1m]` selector stripped first. An
alternate engine's *default* resolves through `_alt_model`, the same resolver the spawn path uses,
so the note and the runtime cannot disagree; an explicit id is trusted whatever route it takes,
which keeps a custom provider serving a real Claude model inside the rule.
**Risk accepted:** the directive must never cap reasoning. It says so itself ("style, not a
capability cap"). **Cost:** the note is 1,051 chars ≈ 262 tokens. **State:** shipped and reviewed
(four passes; the matcher was wrong twice and the review caught both).

### D4 — `studio-sonnet` → **(a)+(b) routed by default, scope bounded**
The description now claims **scoped, verifiable work** — retrieval and search fan-outs, mechanical
gate-checked sweeps, checking a claim against evidence — *and refuses judgment work in the same
breath*. (b) was already delivered by D5's scope rule.
**Saving:** the baseline is 18,974 Opus subagent calls, $1,398.36 — 43% of calls, 38% of spend —
and the Studio's own routing policy already assigns that work away from the lead. **Risk
accepted:** the model may over-route judgment work; the explicit refusal clause and the routing
invariant are the mitigation, and the invariant is the thing that must not bend.
**NOT done, on purpose:** the `studio-sonnet-5-5-v1` marker was **not** bumped. It exists for a
genuinely NEW worker, and bumping it would force every live session to respawn — exactly what §7
constraint 1 forbids. A live session already has the worker; only its guidance changed, so it rides
the next natural start. **State:** shipped; `sonnet_test.py` updated to encode the new policy.

### D5 — Subagent retry/failure policy → **waste-targeting, never a capability cap**
Refuse the **unchanged** repeat; allow a retry when the cause was transient or something changed;
rewrite scope as *report-and-let-the-parent-decide* with an explicit escape when the task genuinely
needs the material. **Saving:** $19.40 of the $28 lost in the measured window went to calls that
waited 5–6.5 minutes and lost the 5-minute cache. **Risk accepted:** a worker may still spend more
than it needed to; the rule asks it to justify continuing rather than forbidding it, because
nothing establishes that work past a threshold is waste. **State:** shipped and reviewed.

### D6 — 1M control → **(b) per conversation**, and the respawn trigger is gone
`cc_1m` was read live on every send, which silently made it part of the session signature: flipping
it mid-conversation respawned the CLI and re-sent the whole conversation under a new prefix — a
cache **write** where the same request would have been a **read**, about **$6.50 on an 800k
conversation**. The switch was never the expensive part; carrying a large conversation across the
switch was.
Now the choice is recorded per conversation (`mission.remember_window`) when the CLI reports the
session id, resolved by `_resolve_window` before the model string is built, and threaded to the
launch so the environment gate agrees with the model. The global setting is only the **default for
the next new conversation**, and `cc_1m` is no longer in `_note_sig()` — so moving it cannot
respawn anything.
**Saving:** it removes a respawn trigger outright, and it converts "get a big window when I need
it" from a mid-conversation flip ($6.50) into a fresh launch that pays one cold write of a *small*
context. **Risk accepted:** a conversation's window cannot change while it lives — the user must
start a new one. That is the intended trade, and §4.3 already said "never toggle 1M
mid-conversation"; this makes it structural rather than a warning.
**State:** shipped; `plan_usage_test.test_context_switch_does_not_respawn_idle_session` replaces the
test that asserted the old (respawn-causing) behaviour, and `window_respawn_test.py` covers the new
one.

### D7 — Warn before an expensive respawn → **yes, ask, and only when the number is real**
The Studio now refuses an expensive sig-driven restart with a `confirm_respawn` payload (tokens,
dollars, which settings, and a ready sentence), and proceeds when re-sent with
`confirm_respawn: true`. Picking a different conversation or starting a new one never asks — those
are deliberate actions whose cost the user already chose.
**The cost shown is the DIFFERENCE, not the whole context** — what the send would have paid anyway
is a cache read; the respawn makes it a cache write. Three things keep it honest: it stays silent
when the cache has **expired** (the write would happen regardless, so a respawn costs nothing
extra), silent below **$1.00**, and silent for a model with no rate card rather than inventing a
number. **Risk accepted:** one extra round trip when it fires, and an unknown model fails quiet —
it will not warn. **State:** shipped; the existing post-hoc `respawn_reason` toast stays as the
fallback for respawns that were accepted or too cheap to ask about.

### The metrics §8 asked to move

| metric | baseline | decided | expected |
|---|---|---|---|
| median / p90 request context | 118,814 / 407,335 | D2 = 400k | tail capped; median untouched by design |
| calls ≥400k context | 10.2% | D2 = 400k | the 4,557 calls over 400k are the ones compaction now bounds |
| Bash calls | 34,362 | D1 note | ↓ per-task, via the ~97% that were sequential |
| Opus subagent calls | 18,974 (43%) | D4 routes + D5 scope | ↓ as scoped work moves to Sonnet |
| Opus cache-write cost | $1,281 (35%) | D6 + D7 | ↓ — one respawn trigger removed, the rest now asked about |
| cost per Opus round trip | $0.050 median | D1 + D2 | ↓ |

**What none of this proves.** There is still no controlled before/after workload, so every saving
above is arithmetic on the measured baseline, not an observed improvement — and no quality effect
is claimed in either direction. The `cc_compact_window` and routing figures in particular are
counterfactual: they say what the same calls *would* have cost under the new setting.

---

## Appendix C — Second independent review and corrections (2026-11-16)

D2/D4/D6/D7 were reviewed by **gpt-6.1-sol** (Codex CLI, `-s read-only`) against the full change
set. **Verdict: REJECT** — D2 and D4 sound, D6 and D7 carrying six concrete defects. Every one was
reproducible and every one was fixed:

| # | decision | finding | action taken |
|---|---|---|---|
| 1 | D6 | **The most likely thing to bite.** Removing one element from `_note_sig()` changed its length 13 → 12. An adopted session's stored signature is compared **positionally**, so every session alive across the upgrade differed from its own record and would respawn — and, with D7 landed, would be *asked to*. A change the user never made. | The slot was **kept**, in its old position and with its old length, and now carries the **conversation's** resolved window instead of the live global. Flipping the switch still cannot move it, and the tuple is the same shape it has always been. `window_respawn_test` and `plan_usage_test` now assert `len == 13`, so this cannot be "tidied" away again. |
| 2 | D7 | A **1-hour** cache write was priced at the **5-minute** rate: at 800k Opus it reported $3.84 instead of $6.24, and at 150k it suppressed a warning for a real $1.17. | `_respawn_warning` now prices `cache_write_1h` when the session's `cache_ttl` is a 1-hour one, and `cw5m` otherwise. Two tests pin both rates and the 150k case. |
| 3 | D6 | The live fill meter still read the global switch (`project_context()` and the post-compaction estimate), so a 200k conversation could be drawn against a 1M window and read 4x emptier than it was. | `model_window(model, used, one_m)`, `_context_info(entries, one_m)` and `_apply_compact_hook` now take the conversation's window; the call sites pass `window_for(project_id, <that transcript>)`. The note that tells the **model** its own window was threaded the same way — its docstring already promised the meter and the model "can never disagree", and D6 had quietly broken that. |
| 4 | D7 | The route defaulted every caller to "ask", but the quick-action sends in Workspace only print the error they get back — so those actions would be **blocked** by a question they cannot show. | The route's default is now `None` = **do not ask**. The chat composer sends `confirm_respawn: false` explicitly to opt in, and `true` to accept. Callers that cannot show a dialog behave exactly as before. |
| 5 | D6 | A **fresh terminal or one-shot** conversation never records its window — recording depended on the streaming reader's init event, which those paths never see — so a later global flip would re-window it on resume. | Added a **pending** slot: a fresh launch parks its choice under the project, the streaming init handler clears it as it writes the real record, and `_resolve_window` claims it the first time the conversation is identified. Claiming clears it, so it cannot be taken twice. |
| 6 | D6 | Frontend: `newSession ? oneM : undefined` missed backend-fresh conversations, whose saved choice was dropped and whose selector was disabled. | The gate is now the **backend's own rule** (`new_session or no session id`). Where that over-approximates — a live pane passes `session: ""` while a conversation is running — the backend holds that conversation's record and keeps it, so the extra field is ignored rather than obeyed. |

**Two process notes worth keeping.** The reviewer was given the **full** diff, not a filtered one,
because hunk-level filtering had silently dropped the `def _resolve_window` body — a filtered patch
that excludes the code under review is worse than a noisy one. And the check that caught it was a
literal search of the diff for every symbol the change set is supposed to add; that check is worth
repeating on any future patch.

**What the review did not clear, and this brief does not claim:**
- No before/after workload. The savings are arithmetic; the absence of harm to quality is argued
  from the invariant, not measured.
- The 400k default remains a **provisional** judgement: the figure is a ceiling that excludes the
  cost of the extra compactions themselves, and no conversation in the sample ever peaked above
  967k, so the whole comparison is counterfactual.
- A **pending** window is keyed by project and carries **no identity of its own**, so it cannot
  check that the conversation claiming it is the one it was parked for. What bounds it: only the
  **one-shot and terminal** paths park at all (the streaming path records the real id from the CLI's
  init event, so a guess there would be pure orphan); parking happens only **after the process is
  created**; the claim is **atomic**; and resolving a **recorded** conversation clears the slot.
  What is NOT bounded, stated exactly as the reviews proved it: (a) a **rejected** send does not
  clear an existing parked value — only a named resolution or a new recording does; (b) an
  **unrecorded** named conversation **claims and stores** the parked value, so the guess CAN be
  applied to the wrong conversation; (c) "success" means the process was created, not that a
  conversation exists, so a CLI that exits at once still leaves a slot; (d) a process that exits
  between `send()`'s snapshot of the live chat and the streaming path's own dead-entry check makes
  that one launch use the other conversation's window.
  Every one of those outcomes is one conversation running with another's window. That is USUALLY a
  cost and not lost work — but not always, and this brief will not round it off: a wrongly
  **narrowed** launch can auto-compact the conversation before anyone notices, and that context is
  not recovered. What is and is not permanent: **an existing record can never be moved**, because
  `remember_window` applies write-once *inside* its lock, returns the value that actually landed,
  and the resolver now launches on that returned value rather than its own; but **(b) IS
  permanent** — a parked guess claimed by the wrong unrecorded conversation becomes that
  conversation's record, and write-once then preserves the wrong value for its whole life. That is
  the one outcome here that survives its own correction, and it is why the parked slot is bounded
  as tightly as it is. The compaction consequence is **unverified**: nothing in this change set
  measures what a wrongly narrowed launch actually discarded.
- Four review rounds went into this one mechanism, and the first three found the same root cause
  wearing different clothes: a project-wide guess with no identity is easy to leak and easy to
  misattribute. The lesson recorded here is that the bounds above are the *design*, not cleanup —
  any future change that parks a choice must land inside them or the same findings return.
- `not-a-model-at-all` has no rate card and therefore produces **no warning**. That is the safe
  direction, but it means a genuinely expensive model missing from `pricing.py` would go unasked.

### Appendix C, second pass

The first revision was re-reviewed and **rejected again** — four findings cleared, two still
partial, each with a read-only reproduction. Fixed:

| # | finding | action taken |
|---|---|---|
| 1 | The overview combined the **newest transcript's usage** with the **pinned conversation's window**; with no pin it fell back to the global even when the transcript had a record. | `_context_info` is now given `window_for(proj.id, newest.stem)` — the window of the conversation whose usage is actually being measured, which is the only denominator that can be right when the two differ. |
| 2 | Subagent cards still called `model_window(model)` with no conversation value. | `mission.window_for_session(session_id)` looks the window up by conversation id alone, which is what a subagent row can supply (it holds a transcript path, not a project). |
| 3 | The terminal path parked its choice only when the caller passed `fresh`; the default case — an empty workspace with no session to resume — is *also* a fresh conversation, and parked nothing. | Parking now uses the **same expression `_resolve_window` uses** (`fresh or not session_id`), so "is this a new conversation" cannot be answered two different ways in one function. |
| 4 | **Claim-once was not atomic.** The pending value was read and then written under two separate lock acquisitions, so a controlled two-thread reproduction had **both conversations claim and store the same window**. | `mission.claim_pending_window` does the read, the write and the clear under **one** lock, and returns `None` if it cannot record the claim — better to fall through to the default than to act on a claim that was never saved. A threaded test now pins it. |

**The lesson from both passes, worth more than the fixes.** The review's two hardest findings were
about *two views of one fact* drifting apart — usage and window, and pending and identity. Neither
was a crash; both were the kind of defect that reads as a plausible number on screen. Where a value
is derived from a conversation, this change set now passes the conversation, not the ambient
default, and says so at each site.

### Appendix C, third pass

Two more findings, one of them the sharpest of the whole program because it needed no edge case at
all:

| # | finding | action taken |
|---|---|---|
| 5 | **The window was resolved for the wrong conversation.** `send()` computed the target as `session or newest_session`, but the streaming path resumes `live.session_id` when a process is already up. With a live 1M chat A and a merely-mentioned 200k chat B, B was pinned as active, B's window was resolved, A was resumed — and the init handler then **overwrote A's own 1M record with 200k**. No parked value, no concurrency, no unusual input. | `send()` now picks the target by the **same rule `_send_streaming` uses**: a live process's conversation wins over `newest_session` when no session is named, and a dead entry is ignored exactly as `_send_streaming` pops it. The two halves of a send can no longer disagree about which chat it is — which is the same "two views of one fact" failure as above, in its purest form. |
| 6 | An **alt-engine one-shot** send (Qwen/Kimi with streaming off) raised `UnboundLocalError` **after** spawning and registering the process: `fresh` was bound only inside the native-Claude branch. A turn that had already launched, then threw. | `fresh` and the new `park_choice` are **bound before the branch**, and the one-shot path reads `park_choice` — never a local that only sometimes exists. A regression test drives that exact path and asserts the send returns ok with its pid. |

A fourth pass then found two more, both in the same family — a guarantee asserted but not enforced:

| # | finding | action taken |
|---|---|---|
| 7 | **Write-once was checked outside the lock.** The absence test and the insert were separate critical sections, so a writer that had already passed the test could overwrite a record that landed in between. | `only_if_absent` moved **inside** `_remember_window_raw`'s single lock; the test and the insert are now one critical section, with a barrier-controlled test. |
| 8 | **The losing resolver still used its own value.** Write-once preserved the winner's record, but the resolver returned the value it *wanted*, so the launch and the record could disagree — the record said 1M while the environment set `CLAUDE_CODE_DISABLE_1M_CONTEXT`. | `_remember_window_raw` now **returns the value actually stored**, `remember_window` propagates it, and `_resolve_window` launches on that. |

**Final verdict: APPROVE** (ninth pass), with the race reproduced independently, the return contract
verified over 200 barrier runs, and every caller of `remember_window` checked for the assumption
that its argument won. The reviewer confirmed the residual paragraph now states the limits without
rounding them off.

**What nine passes actually cost and bought.** The first six found real defects in a change set that
looked finished and passed its tests at every stage — a signature length that would have respawned
every live session, a cache rate that understated a long conversation's rewrite by 40%, a meter
reading a window from the wrong conversation, and a resolver that launched on a window the record
did not agree with. None of those were caught by 86 test files; all were caught by an independent
reader who was told to reproduce rather than to review. The last three passes were about one
mechanism — a project-wide parked guess — and the honest conclusion is recorded above: the bounds
are the design, and one exposure (b) is permanent.




