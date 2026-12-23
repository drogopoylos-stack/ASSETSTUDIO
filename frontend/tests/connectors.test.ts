import assert from "node:assert/strict";
import { connectorHits, connectorSlug, connectorState, connectorTitle } from "../src/components/connectors";

const rows = ["claude.ai Claude Docs", "claude.ai Gmail", "claude.ai Google Docs", "flow"].map((name) => ({ name, on: false }));
const hits = (q: string) => connectorHits(rows, q).map((r) => connectorSlug(r.name));
assert.deepEqual(hits(""), []);                       // a bare "/" leaves the room to the skills
assert.deepEqual(hits("m"), []);
assert.deepEqual(hits("mcp"), ["claude-docs", "gmail", "google-docs", "flow"]);
assert.deepEqual(hits("gma"), ["gmail"]);
assert.deepEqual(hits("docs"), ["claude-docs", "google-docs"]);     // any word of the name finds it
assert.deepEqual(hits("google-d"), ["google-docs"]);
assert.deepEqual(connectorHits(undefined, "mcp"), []);
assert.equal(connectorTitle("vids"), "Vids");
assert.equal(connectorState({ name: "x", on: true, status: "connected", tools: ["a"] }).text, "Ready · 1 tool");
assert.equal(connectorState({ name: "x", on: true }).tone, "quiet");
console.log("connectors: ok");
