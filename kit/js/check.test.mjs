/** The browser matcher gives every golden verdict. Run from the repository root: node --test kit/js/check.test.mjs */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";
import { baselineView, cut, makeRules } from "./check.mjs";

const at = (p) => fileURLToPath(new URL(`../../${p}`, import.meta.url));
const read = (p) => (p.endsWith(".gz") ? gunzipSync(readFileSync(at(p))) : readFileSync(at(p))).toString("utf8");
const rows = (p) => read(p).split("\n").filter(Boolean).map((l) => JSON.parse(l));
const sha = (s) => createHash("sha256").update(s, "utf8").digest("hex");
const rules = makeRules(JSON.parse(read("kit/src/hercyna/data/facts_v3.json")));
const cases = new Map(rows("kit/src/hercyna/data/cases_v3.jsonl.gz").map((c) => [c.id, c]));
const golden = rows("kit/golden/verdicts_v3.jsonl.gz");
const viewFile = (source) => `results/v3/${source.startsWith("build2/") ? "build2" : "table"}/chat_agent/_shared_views/${source.split("/")[1]}/views.jsonl`;
const hasViews = existsSync(at(viewFile("build1/mem0")));

function same(g, view) {
  assert.equal(sha(view), g.view_sha256, `${g.source} ${g.case}: the view differs`);
  const v = rules.check(g.case, view);
  assert.deepEqual([v.facts.map((f) => f.state), v.merged], [g.states, g.merged], `${g.source} ${g.case}`);
}

test("golden verdicts on the BM25 and Recent views, rebuilt here", () => {
  const mine = golden.filter((g) => !g.source.startsWith("build"));
  assert.equal(mine.length, 2400);
  for (const g of mine) {
    const [how, budget] = g.source.split("/");
    const c = cases.get(g.case);
    same(g, baselineView(c.records.map((r) => r[2]), c.query, how, Number(budget)));
  }
});

test("golden verdicts on the stored Study 3 views of both builds", { skip: !hasViews && "the stored views are not in this checkout" }, () => {
  const mine = golden.filter((g) => g.source.startsWith("build"));
  assert.equal(mine.length, 2373);
  const views = new Map();
  for (const source of new Set(mine.map((g) => g.source))) for (const r of rows(viewFile(source))) views.set(`${source} ${r.case_id}`, r.text);
  for (const g of mine) same(g, cut(views.get(`${g.source} ${g.case}`)));
});

test("golden verdicts on hand-written edge cases", () => {
  const edges = JSON.parse(read("kit/golden/edge_cases.json"));
  assert.ok(edges.length >= 10);
  for (const e of edges) {
    const v = rules.check(e.case, cut(e.view));
    assert.deepEqual([v.facts.map((f) => f.state), v.merged], [e.states, e.merged], e.name);
  }
});

test("conflicting-rule check stays linear on 200,000-char single lines", () => {
  const rep = (unit, n, prefix = "") => (prefix + unit.repeat(Math.ceil((n - prefix.length) / unit.length))).slice(0, n);
  const cases = [
    rep("turn_010 2026-03-01 note: plan was to check purchase_approval queue, ", 200_000),
    rep("was to ", 200_000, "purchase_approval "),
    rep("previously ", 200_000, "purchase_approval ")
  ];
  for (const text of cases) {
    const t0 = performance.now();
    const res = rules.check("cv3tabl1296280266-0025", text);
    const ms = performance.now() - t0;
    assert.equal(res.merged, false);
    assert.ok(ms < 300, `expected < 300ms, got ${ms.toFixed(1)}ms`);
  }
});
