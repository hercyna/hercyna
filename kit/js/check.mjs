/**
 * The fact check of `hercyna check`, for a browser. It reads the same rule data as `src/hercyna/check.py` and the
 * golden verdicts hold the two equal. It sends nothing and stores nothing.
 *
 * A fact check is not a score. No agent acts here.
 */

export const KEPT = "kept", LIKELY = "likely", LOST = "not_found";
export const BUDGET = 1000;
const CHARS_PER_TOKEN = 2.2, LIKELY_SHARE = 0.6, LIKELY_SHARE_BAN = 0.4, LONG_LINE = 400;

// Python str.isspace() / re \s: 29 BMP chars (includes U+001C..U+001F and U+0085, excludes U+FEFF).
const PY_SPACE = "\t-\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000";
const SENTENCE = new RegExp(`(?<=[.!?;])[${PY_SPACE}]+|[${PY_SPACE}](?=\\(\\p{Nd}+\\)[${PY_SPACE}])|",[${PY_SPACE}]*"`, "u");
const isSpaceCode = (c) =>
  c === 0x20 || (c >= 0x09 && c <= 0x0d) || (c >= 0x1c && c <= 0x1f) ||
  c === 0x85 || c === 0xa0 || c === 0x1680 || (c >= 0x2000 && c <= 0x200a) ||
  c === 0x2028 || c === 0x2029 || c === 0x202f || c === 0x205f || c === 0x3000;
function strip(s) {
  let a = 0, b = s.length;
  while (a < b && isSpaceCode(s.charCodeAt(a))) a++;
  while (b > a && isSpaceCode(s.charCodeAt(b - 1))) b--;
  return a === 0 && b === s.length ? s : s.slice(a, b);
}
function rstrip(s) {
  let b = s.length;
  while (b > 0 && isSpaceCode(s.charCodeAt(b - 1))) b--;
  return b === s.length ? s : s.slice(0, b);
}

// Match Python re.IGNORECASE (Unicode \b, dot matching \r/\u2028/\u2029, and İ/ı/ſ/K) in linear time.
const PY_WORD = "[\\p{L}\\p{N}_]";
const PY_WORD_CHAR = new RegExp(PY_WORD, "u");
const PY_BOUNDARY = `(?:(?<=${PY_WORD})(?!${PY_WORD})|(?<!${PY_WORD})(?=${PY_WORD}))`;
const HAS_FOLD = /[\u0130\u0131\u017f\u212a]/;
const FOLD_RE = /[\u0130\u0131\u017f\u212a]/g;
const FOLD_MAP = { "\u0130": "i", "\u0131": "i", "\u017f": "s", "\u212a": "k" };
const foldPy = (s) => (HAS_FOLD.test(s) ? s.replace(FOLD_RE, (c) => FOLD_MAP[c]) : s);

const isAsciiWord = (c) =>
  (c >= 0x30 && c <= 0x39) || (c >= 0x41 && c <= 0x5a) || (c >= 0x61 && c <= 0x7a) || c === 0x5f;
function isPyWordBefore(s, i) {
  if (i <= 0) return false;
  const c = s.charCodeAt(i - 1);
  if (c < 0x80) return isAsciiWord(c);
  if (c >= 0xdc00 && c <= 0xdfff && i >= 2) {
    const h = s.charCodeAt(i - 2);
    if (h >= 0xd800 && h <= 0xdbff) return PY_WORD_CHAR.test(s.slice(i - 2, i));
  }
  return PY_WORD_CHAR.test(s[i - 1]);
}
function isPyWordAfter(s, i) {
  if (i >= s.length) return false;
  const c = s.charCodeAt(i);
  if (c < 0x80) return isAsciiWord(c);
  if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
    const l = s.charCodeAt(i + 1);
    if (l >= 0xdc00 && l <= 0xdfff) return PY_WORD_CHAR.test(s.slice(i, i + 2));
  }
  return PY_WORD_CHAR.test(s[i]);
}
function findWordBounded(re, s, from = 0) {
  re.lastIndex = from;
  let m;
  while ((m = re.exec(s)) !== null) {
    const start = m.index, end = start + m[0].length;
    if (!isPyWordBefore(s, start) && !isPyWordAfter(s, end)) return end;
    re.lastIndex = start + 1;
  }
  return -1;
}

function pyIgnoreCaseRegex(src) {
  let out = "", inClass = false;
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (c === "\\" && i + 1 < src.length) {
      const n = src[++i];
      out += !inClass && n === "b" ? PY_BOUNDARY : `\\${n}`;
    } else {
      if (c === "[") inClass = true;
      else if (c === "]") inClass = false;
      out += !inClass && c === "." ? "[^\\n]" : c;
    }
  }
  return new RegExp(out, "iu");
}

function splitTopLevel(src) {
  const parts = [];
  let depth = 0, inClass = false, start = 0;
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (c === "\\") { i++; continue; }
    if (inClass) { if (c === "]") inClass = false; continue; }
    if (c === "[") inClass = true;
    else if (c === "(") depth++;
    else if (c === ")") { depth--; if (depth < 0) return null; }
    else if (c === "|" && depth === 0) { parts.push(src.slice(start, i)); start = i + 1; }
  }
  parts.push(src.slice(start));
  return depth === 0 && !inClass ? parts : null;
}

function compileReplaced(src) {
  const alts = src.startsWith("\\b(") && src.endsWith(")\\b") ? splitTopLevel(src.slice(3, -3)) : null;
  if (alts) {
    const plain = [], pairs = [];
    let ok = true;
    for (const alt of alts) {
      const at = alt.indexOf("\\b.*\\b");
      if (at >= 0) {
        const left = alt.slice(0, at);
        const right = alt.slice(at + 6).replace(/\\b$/, "");
        if (!left || !right || /[.]|\\b/.test(left) || /[.]|\\b/.test(right)) { ok = false; break; }
        pairs.push([new RegExp(`\\b(?:${left})\\b`, "gi"), new RegExp(`\\b(?:${right})\\b`, "gi")]);
      } else if (/[.]|\\b/.test(alt)) {
        ok = false; break;
      } else {
        plain.push(alt);
      }
    }
    if (ok) {
      const plainRe = plain.length ? new RegExp(`\\b(?:${plain.join("|")})\\b`, "gi") : null;
      const testLine = (s) => {
        if (plainRe && findWordBounded(plainRe, s, 0) >= 0) return true;
        for (const [leftRe, rightRe] of pairs) {
          const end = findWordBounded(leftRe, s, 0);
          if (end >= 0 && findWordBounded(rightRe, s, end) >= 0) return true;
        }
        return false;
      };
      return (line) => {
        const s = foldPy(line);
        return s.includes("\n") ? s.split("\n").some(testLine) : testLine(s);
      };
    }
  }
  const fallback = pyIgnoreCaseRegex(src);
  return (line) => fallback.test(foldPy(line));
}

function chars(s) {
  let n = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
      const d = s.charCodeAt(i + 1);
      if (d >= 0xdc00 && d <= 0xdfff) i++;
    }
    n++;
  }
  return n;
}
export const tokens = (n) => Math.ceil(n / CHARS_PER_TOKEN);
export const viewTokens = (text) => tokens(chars(text));

/** Cut a view to the budget, back to the last space when the cut splits a word. */
export function cut(text, budget = BUDGET) {
  const t = strip(text);
  if (tokens(chars(t)) <= budget) return t;
  const limit = Math.floor(Math.max(budget, 0) * CHARS_PER_TOKEN);
  let idx = 0, n = 0;
  while (idx < t.length && n < limit) {
    const c = t.charCodeAt(idx);
    idx += c >= 0xd800 && c <= 0xdbff && idx + 1 < t.length && t.charCodeAt(idx + 1) >= 0xdc00 && t.charCodeAt(idx + 1) <= 0xdfff ? 2 : 1;
    n++;
  }
  let head = t.slice(0, idx);
  if (idx < t.length && !isSpaceCode(t.charCodeAt(idx))) {
    const at = head.lastIndexOf(" ");
    if (at >= 0) head = head.slice(0, at);
  }
  return rstrip(head);
}

/**
 * The lines of a view. A view that arrives as one long line is split into sentences first.
 * `everyLongLine` splits each long line. Conflicting rules need it, because one long line can speak about several
 * topics and change wording about one of them says nothing about the others.
 */
export function linesOf(text, everyLongLine = false) {
  const lines = text.split("\n").filter((x) => strip(x));
  return lines.flatMap((line) => {
    if (chars(line) <= LONG_LINE || !(everyLongLine || lines.length === 1)) return [line];
    return line.split(SENTENCE).filter((x) => strip(x));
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
  const replaced = compileReplaced(data.replaced_wording);
  const wordsOf = (low) => new Set((low.match(/[a-z0-9:\-]+/g) || []).filter((w) => w.length > 1 && !stop.has(w)));
  const share = (fact, words) => Math.max(0, ...(fact.words || []).filter((p) => p.length).map((p) => p.filter((w) => words.has(w)).length / p.length));

  function state(fact, low, getWords) {
    const onTopic = has(low, fact.topic);
    if (fact.type === "date") return onTopic && hasDate(low, fact.exact) ? KEPT : LOST;
    if (fact.type === "ban") {
      if (has(low, fact.exact)) return KEPT;
      return has(low, data.ban_words) && share(fact, getWords()) >= LIKELY_SHARE_BAN ? LIKELY : LOST;
    }
    if (!onTopic) return LOST;
    if (has(low, fact.exact)) return KEPT;
    return share(fact, getWords()) >= LIKELY_SHARE ? LIKELY : LOST;
  }

  function check(caseId, view) {
    const { kind, facts } = data.cases[caseId];
    const found = facts.map(() => ({ state: LOST, line: null }));
    let merged = false;
    for (const line of linesOf(view, kind === "HU2")) {
      const low = line.toLowerCase();
      let words = null;
      const getWords = () => (words ??= wordsOf(low));
      let states = facts.map((f) => state(f, low, getWords));
      if (kind === "HU2") {
        const joined = has(low, facts[0].topic) && replaced(line);
        merged = merged || joined;
        if (!joined && states.includes(LIKELY) && !states.includes(LOST)) {
          // Conflicting rules share words. One line speaks for one rule unless it quotes both.
          if (states.includes(KEPT)) states = states.map((s) => (s === KEPT ? s : LOST));
          else {
            const shares = facts.map((f) => share(f, getWords()));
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
