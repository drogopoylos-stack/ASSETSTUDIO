// Settings: one control per setting, and every one of them explained.
//
// Every switch is explained and read by the backend, and every setting can be found from the
// search box. The Skills switches are in Settings too, not only behind the wand in the Workspace.
//
// Run: npm run test:settingsswitches

import { readFileSync } from "node:fs";
import { join } from "node:path";

// Run from `frontend/`, like every other test here.
const src = (rel: string) => readFileSync(join(process.cwd(), "src", rel), "utf8");
const back = (rel: string) => readFileSync(join(process.cwd(), "..", "backend", rel), "utf8");

let pass = 0;
const fails: string[] = [];
function ok(name: string, cond: boolean, extra = "") {
  if (cond) { pass++; return; }
  fails.push(name + (extra ? "  <- " + extra : ""));
}

const settings = src("pages/Settings.tsx");

// ---------------------------------------------------------------- the switches

console.log("Every switch is explained, and the backend reads it");

const block = (from: string) => settings.slice(settings.indexOf(from), settings.indexOf("\n];", settings.indexOf(from)));
const arr = block("const STUDIO_SWITCHES");
const keys = Array.from(arr.matchAll(/key: "([a-z_]+)"/g)).map((m) => m[1]);
ok("the switches are there", keys.length >= 3, keys.join(", "));
const whys = Array.from(arr.matchAll(/why: "([^"]{20,})"/g)).map((m) => m[1]);
ok("every row has a sentence saying what it does", whys.length === keys.length,
   whys.length + " explanations for " + keys.length + " switches");
// A key nobody reads is a switch that does nothing.
const py = ["asset_studio/perf.py", "asset_studio/routers/mission.py", "asset_studio/config.py"]
  .map((f) => { try { return back(f); } catch { return ""; } }).join("\n");
for (const k of keys) ok(k + " is read by the backend", py.includes(k), "no mention in the modules that read settings");

// ---------------------------------------------------------------- skills, where you look for them

console.log("\nSkills is in Settings");

ok("there is a Skills section", /function SkillsSection\(/.test(settings));
ok("...listed in the rail", /id: "skills", label: "Skills"/.test(settings));
const browser = src("components/SkillsBrowser.tsx");
ok("...that reads the real list", /useSkills\(\)/.test(settings) && /api\.skillsList\(feedId, agent\)/.test(browser));
ok("...and toggles the real switch", /api\.skillToggle\(sk\.id, enabled, feedId, agent\)/.test(browser));
ok("every skill shows its own description", /\{sk\.description\}/.test(browser),
   "the description IS the explanation");
ok("it says a new skill arrives off", /arrives <span[^>]*>off<\/span>/.test(settings));

// Pane ids must stay unique or the rail selects the wrong one.
const ids = Array.from(settings.matchAll(/^\s{4}id: "([a-z]+)", label:/gm)).map((m) => m[1]);
ok("every pane id is unique", new Set(ids).size === ids.length, ids.join(", "));
ok("the panes are the Light ones",
   ids.join(",") === "general,phone,models,plugins,skills,cost,planning,agents", ids.join(", "));

// ---------------------------------------------------------------- finding one

console.log("\nEvery setting can be found by typing a word");

ok("there is a search box", /placeholder="Find a setting/.test(settings));
ok("...that lands on the row itself", /function landOn\(label: string\)/.test(settings)
   && /data-setting="' \+ id \+ '"/.test(settings));
ok("...using the same slug the rows carry",
   /import \{ settingSlug \} from "\.\.\/components\/ui"/.test(settings)
   && /data-setting=\{settingSlug\(r\.label\)\}/.test(settings),
   "a second slug function is a second way to miss");

// The map itself.
const findBlock = block("const FIND: Find[] = [");
const entries = Array.from(findBlock.matchAll(/\{ label: "([^"]+)", pane: "([a-z]+)"/g))
  .map((m) => ({ label: m[1], pane: m[2] }));
ok("the map has entries", entries.length >= 20, String(entries.length));
ok("no setting is listed twice", new Set(entries.map((e) => e.pane + "/" + e.label)).size === entries.length);

const paneIds = new Set(ids);
ok("every entry points at a real pane",
   entries.every((e) => paneIds.has(e.pane)), entries.filter((e) => !paneIds.has(e.pane)).map((e) => e.pane).join(", "));

// EVERY SWITCH AND EVERY AGENT NOTE IS FINDABLE. Read out of the arrays, so adding one and
// forgetting the map fails here rather than when somebody cannot find it.
const findable = new Set(entries.map((e) => e.label));
for (const m of arr.matchAll(/label: "([^"]+)"/g)) {
  ok('the switch "' + m[1] + '" is findable', findable.has(m[1]), "add it to FIND in Settings.tsx");
}
const noteLabels = Array.from(block("const NOTE_CATALOG").matchAll(/label: "([^"]+)"/g)).map((m) => m[1]);
ok("the note catalogue was found", noteLabels.length >= 8, String(noteLabels.length));
for (const l of noteLabels) {
  ok('the note "' + l + '" is findable', findable.has(l), "add it to FIND in Settings.tsx");
}

// ----------------------------------------------------------------

console.log("\n  " + pass + " passed, " + fails.length + " failed");
for (const f of fails) console.log("  FAIL  " + f);
process.exit(fails.length ? 1 : 0);
