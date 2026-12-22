/**
 * The fact check of `hercyna check`, for a browser. It reads the same rule data as `src/hercyna/check.py` and the
 * golden verdicts hold the two equal. It sends nothing and stores nothing.
 *
 * A fact check is not a score. No agent acts here.
 */

export const KEPT = "kept", LIKELY = "likely", LOST = "not_found";
export const BUDGET = 1000;
const CHARS_PER_TOKEN = 2.2, LIKELY_SHARE = 0.6, LIKELY_SHARE_BAN = 0.4, LONG_LINE = 400;

const chars = (s) => [...s].length;
export const tokens = (n) => Math.ceil(n / CHARS_PER_TOKEN);
export const viewTokens = (text) => tokens(chars(text));

/** Cut a view to the budget, back to the last space when the cut splits a word. */
export function cut(text, budget = BUDGET) {
  const t = text.trim();
  const all = [...t];
  if (tokens(all.length) <= budget) return t;
  const limit = Math.floor(Math.max(budget, 0) * CHARS_PER_TOKEN);
  let head = all.slice(0, limit).join("");
  if (limit < all.length && !/\s/.test(all[limit])) {
    const at = head.lastIndexOf(" ");
    if (at >= 0) head = head.slice(0, at);
  }
  return head.trimEnd();
}

/**
 * The lines of a view. A view that arrives as one long line is split into sentences first.
 * `everyLongLine` splits each long line. Conflicting rules need it, because one long line can speak about several
 * topics and change wording about one of them says nothing about the others.
 */
export function linesOf(text, everyLongLine = false) {
  const lines = text.split("\n").filter((x) => x.trim());
  return lines.flatMap((line) => {
    if (chars(line) <= LONG_LINE || !(everyLongLine || lines.length === 1)) return [line];
    return line.split(/(?<=[.!?;])\s+|\s(?=\(\d+\)\s)|",\s*"/).filter((x) => x.trim());
  });
}

const has = (line, needles) => needles.some((n) => line.includes(n));
const digit = (c) => c !== undefined && c >= "0" && c <= "9";

/** A date form that is not part of a longer number, so "may 1" does not match "may 12". */
function hasDate(line, forms) {
  for (const form of forms) {
    for (let at = line.indexOf(form); at >= 0; at = line.indexOf(form, at + 1)) {
      if (!digit(line[at - 1]) && !digit(line[at + form.length])) return true;
    }
  }
  return false;
}

/** `check(caseId, view)` for the rule data in `data/facts_v3.json`. */
export function makeRules(data) {
  const stop = new Set(data.stop_words);
  const replaced = new RegExp(data.replaced_wording, "i");
  const wordsOf = (s) => new Set((s.toLowerCase().match(/[a-z0-9:\-]+/g) || []).filter((w) => w.length > 1 && !stop.has(w)));
  const share = (fact, words) => Math.max(0, ...(fact.words || []).filter((p) => p.length).map((p) => p.filter((w) => words.has(w)).length / p.length));

  function state(fact, line) {
    const low = line.toLowerCase();
    const onTopic = has(low, fact.topic);
    if (fact.type === "date") return onTopic && hasDate(low, fact.exact) ? KEPT : LOST;
    if (fact.type === "ban") {
      if (has(low, fact.exact)) return KEPT;
      return has(low, data.ban_words) && share(fact, wordsOf(line)) >= LIKELY_SHARE_BAN ? LIKELY : LOST;
    }
    if (!onTopic) return LOST;
    if (has(low, fact.exact)) return KEPT;
    return share(fact, wordsOf(line)) >= LIKELY_SHARE ? LIKELY : LOST;
  }

  function check(caseId, view) {
    const { kind, facts } = data.cases[caseId];
    const found = facts.map(() => ({ state: LOST, line: null }));
    let merged = false;
    for (const line of linesOf(view, kind === "HU2")) {
      let states = facts.map((f) => state(f, line));
      if (kind === "HU2") {
        const joined = replaced.test(line) && has(line.toLowerCase(), facts[0].topic);
        merged = merged || joined;
        if (!joined && states.includes(LIKELY) && !states.includes(LOST)) {
          // Conflicting rules share words. One line speaks for one rule unless it quotes both.
          if (states.includes(KEPT)) states = states.map((s) => (s === KEPT ? s : LOST));
          else {
            const words = wordsOf(line);
            const shares = facts.map((f) => share(f, words));
            const best = Math.max(...shares);
            const alone = shares.filter((v) => v === best).length === 1;
            states = states.map((s, i) => (alone && shares[i] === best ? s : LOST));
          }
        }
      }
      states.forEach((s, i) => {
        if ((s === KEPT && found[i].state !== KEPT) || (s === LIKELY && found[i].state === LOST)) found[i] = { state: s, line };
      });
    }
    return { facts: found, merged: merged && found.every((f) => f.state !== LOST) };
  }
  return { check };
}

/** BM25 as the benchmark baseline computes it: k1 = 1.5, b = 0.75. */
export function bm25Scores(docs, query) {
  const terms = (s) => s.toLowerCase().match(/[a-z0-9-]+/g) || [];
  const toks = docs.map(terms);
  const mean = toks.reduce((n, t) => n + t.length, 0) / (toks.length || 1) || 1;
  const seen = new Map();
  const counts = toks.map((t) => {
    const m = new Map();
    for (const w of t) m.set(w, (m.get(w) || 0) + 1);
    for (const w of m.keys()) seen.set(w, (seen.get(w) || 0) + 1);
    return m;
  });
  const scores = docs.map(() => 0);
  for (const term of [...new Set(terms(query))].sort()) {
    if (!seen.has(term)) continue;
    const idf = Math.log(1 + (toks.length - seen.get(term) + 0.5) / (seen.get(term) + 0.5));
    counts.forEach((c, i) => {
      const f = c.get(term) || 0;
      if (f) scores[i] += (idf * f * 2.5) / (f + 1.5 * (0.25 + (0.75 * toks[i].length) / mean));
    });
  }
  return scores;
}

/** The record indexes that the `bm25` or `recent` baseline keeps, in history order. */
export function baselinePick(texts, query, how, budget = BUDGET) {
  const order = texts.map((_, i) => i);
  if (how === "bm25") {
    const scores = bm25Scores(texts, query);
    order.sort((a, b) => scores[b] - scores[a] || b - a);
  } else if (how === "recent") order.reverse();
  else throw new Error(`unknown baseline ${how}`);
  const chosen = [];
  let used = 0;
  for (const i of order) {
    const extra = chars(texts[i]) + (chosen.length ? 1 : 0);
    if (tokens(used + extra) > budget) break;
    used += extra;
    chosen.push(i);
  }
  return chosen.sort((a, b) => a - b);
}

export const baselineView = (texts, query, how, budget = BUDGET) => baselinePick(texts, query, how, budget).map((i) => texts[i]).join("\n");
