// The changed-file marks in the file tree: which entry gets which letter.
//
// Run: npm run test:gitmarks

import { buildMarks, markLook, markOf } from "../src/components/gitMarks";

let pass = 0;
const fails: string[] = [];
const eq = (name: string, got: unknown, want: unknown) => {
  if (JSON.stringify(got) === JSON.stringify(want)) pass++;
  else fails.push(`${name}  <- got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`);
};

const m = buildMarks([
  { path: "backend/asset_studio/live.py", state: "modified" },
  { path: "frontend/src/new.ts", state: "untracked" },
  { path: "skills/blender-5/", state: "untracked" },
  { path: "old.txt -> docs/new.txt", state: "renamed" },
]);
const R = "C:\\Users\\me\\STUDIO";

eq("a modified file", markOf(R + "\\backend\\asset_studio\\live.py", false, m), "modified");
eq("a new file", markOf(R + "\\frontend\\src\\new.ts", false, m), "untracked");
eq("a folder above a change", markOf(R + "\\backend", true, m), "dir");
eq("a deeper folder above a change", markOf(R + "\\backend\\asset_studio", true, m), "dir");
eq("an unchanged file", markOf(R + "\\backend\\asset_studio\\main.py", false, m), "");
eq("an unchanged folder", markOf(R + "\\docs\\api", true, m), "");
eq("a new folder git prints as one line", markOf(R + "\\skills\\blender-5", true, m), "untracked");
eq("a rename is shown at its new name", markOf(R + "\\docs\\new.txt", false, m), "renamed");
eq("a name that only ENDS the same is not a match", markOf(R + "\\backend\\asset_studio\\xlive.py", false, m), "");
eq("a workspace inside the repository still matches", markOf("D:\\repo\\backend\\asset_studio\\live.py", false, m), "modified");
eq("nothing changed, nothing shown", markOf(R + "\\backend", true, buildMarks([])), "");
eq("M is yellow", markLook("modified")?.letter, "M");
eq("U is for a new file", markLook("untracked")?.letter, "U");
eq("a folder gets a dot", markLook("dir")?.letter, "●");
eq("an unknown state shows nothing", markLook(""), null);

if (fails.length) { console.log(fails.join("\n")); console.log(`${pass} passed, ${fails.length} failed`); process.exit(1); }
console.log(`  ${pass} passed, 0 failed`);
