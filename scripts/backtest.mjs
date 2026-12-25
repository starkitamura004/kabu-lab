// 朝レポのスコア（加点ルール）のバックテスト
// サイト（site/index.html）の analyze() をそのまま取り出して使うので、画面の計算と食い違わない。
// 各テスト日には、その日までのデータ（直近260営業日の窓）だけで点数を付け、
// 上位10銘柄のその後5・10・20営業日のリターンを SPY と比べ、最大下落率も調べる。
// 使い方: node scripts/backtest.mjs [データのフォルダ（既定 site/data）]
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const DATA = path.resolve(process.argv[2] || path.join(ROOT, "site/data"));
const WIN = 260, STEP = 5, H = [5, 10, 20], TOP = 10;

// ---- サイトの計算コードを取り出す ----
const html = fs.readFileSync(path.join(ROOT, "site/index.html"), "utf8");
function block(start) { // start から、対応する } までを返す
  const i = html.indexOf(start);
  if (i < 0) throw new Error("見つからない: " + start);
  let j = html.indexOf("{", i), d = 0;
  for (let k = j; k < html.length; k++) { const ch = html[k]; if (ch === "{") d++; else if (ch === "}") { d--; if (!d) return html.slice(i, k + 1); } }
  throw new Error("閉じかっこがない: " + start);
}
function stmt(start) { // start から、行末の ; までを返す（1行の const 定義）
  const i = html.indexOf(start); if (i < 0) throw new Error("見つからない: " + start);
  return html.slice(i, html.indexOf("\n", i));
}
const code = [stmt("const sum=a=>"), block("const sma=(a,n)=>"), block("const ema=(a,n)=>"), block("const rsi=(a,n=14)=>"),
  block("function trendline(c)"), block("function levels(o)"), block("function weekly(o)"), block("function analyze(o)")].join(";\n");
const ctx = { IDX: [], Math, console };
vm.createContext(ctx);
vm.runInContext(code + "\n;globalThis.analyze=analyze;", ctx);

// ---- データ ----
const M = JSON.parse(fs.readFileSync(path.join(DATA, "market.json"), "utf8"));
const dates = M.dates.map((d) => new Date(d + "T00:00:00")), N = dates.length, IDXF = M.idx;
const uni = M.stocks.filter((s) => !s.etf && !s.young && /[sn]/.test(s.ix || ""));
const T = {};
for (const s of uni) { try { const t = JSON.parse(fs.readFileSync(path.join(DATA, "t", s.t + ".json"), "utf8")); if (t.c && t.c.length === N) T[s.t] = t; } catch {} }
let spy = null; try { spy = JSON.parse(fs.readFileSync(path.join(DATA, "t", "SPY.json"), "utf8")); } catch {}
if (!spy || spy.c.length !== N) throw new Error("SPY のデータがない");
const tick = Object.keys(T);
console.log(`銘柄 ${tick.length}・営業日 ${N}`);

// ---- テスト ----
const ruleStat = {}, top = [], uniAll = [], ruleDay = {}; // ruleDay: テスト日ごとの「条件あり − 全銘柄」の差
const addRule = (lab, ex) => { const r = (ruleStat[lab] ||= { n: 0, s: H.map(() => 0), w: H.map(() => 0) }); r.n++; H.forEach((h, k) => { r.s[k] += ex[k]; if (ex[k] > 0) r.w[k]++; }); };
for (let e = Math.max(WIN, 260); e < N - Math.max(...H); e += STEP) {
  const s0 = e - WIN + 1; // 窓の始まり
  ctx.IDX = IDXF.slice(s0, e + 1);
  const spyR = H.map((h) => spy.c[e + h] / spy.c[e] - 1);
  const rows = [];
  for (const t of tick) {
    const d = T[t];
    if (d.ipo > s0) continue; // 上場前を含む窓は使わない
    const o = { t, c: d.c.slice(s0, e + 1), h: d.h.slice(s0, e + 1), l: d.l.slice(s0, e + 1), v: d.v.slice(s0, e + 1).map((x) => x || 0), o: d.o.slice(s0, e + 1),
      d: dates.slice(s0, e + 1), off: 0, earn: 999, iv: null }; // 決算日・IVは過去時点の値がないので使わない
    if (o.c.some((x) => !(x > 0))) continue;
    try { ctx.analyze(o); } catch { continue; }
    const fwd = H.map((h) => d.c[e + h] / d.c[e] - 1), ex = fwd.map((r, k) => r - spyR[k]);
    let mn = Infinity; for (let k = 1; k <= 20; k++) mn = Math.min(mn, d.l[e + k] || d.c[e + k]);
    rows.push({ t, score: o.score, chg: o.chg, hits: o.hits.map((x) => x[1]), ex, fwd, dd: mn / d.c[e] - 1 });
  }
  if (rows.length < 50) continue;
  rows.forEach((r) => { r.hits.forEach((h) => addRule(h, r.ex)); addRule("（全銘柄の平均）", r.ex); });
  const uAvg = H.map((_, k) => rows.reduce((a, r) => a + r.ex[k], 0) / rows.length);
  uniAll.push(uAvg);
  const labs = new Set(rows.flatMap((r) => r.hits));
  for (const lab of labs) { const g = rows.filter((r) => r.hits.includes(lab)); if (g.length < 3) continue;
    (ruleDay[lab] ||= H.map(() => [])).forEach((arr, k) => arr.push(g.reduce((a, r) => a + r.ex[k], 0) / g.length - uAvg[k])); }
  rows.sort((a, b) => b.score - a.score || b.chg - a.chg);
  const t10 = rows.slice(0, TOP);
  top.push({ d: M.dates[e], ex: H.map((_, k) => t10.reduce((a, r) => a + r.ex[k], 0) / TOP), fwd: H.map((_, k) => t10.reduce((a, r) => a + r.fwd[k], 0) / TOP),
    dd: t10.reduce((a, r) => a + r.dd, 0) / TOP, worst: Math.min(...t10.map((r) => r.dd)), spy: spyR, names: t10.map((r) => r.t) });
}
const mean = (a) => a.reduce((x, y) => x + y, 0) / a.length, pct = (v) => Math.round(v * 10000) / 100;
function tstat(a, h) { if (a.length < 10) return null; const m = mean(a), sd = Math.sqrt(a.reduce((x, y) => x + (y - m) ** 2, 0) / (a.length - 1));
  return sd > 0 ? Math.round((m / (sd / Math.sqrt(a.length)) / Math.sqrt(Math.max(1, h / STEP))) * 10) / 10 : null; }
const base = ruleStat["（全銘柄の平均）"];
const rules = Object.entries(ruleStat).filter(([k]) => k !== "（全銘柄の平均）").map(([lab, r]) => ({
  rule: lab, n: r.n,
  ex: H.map((_, k) => pct(r.s[k] / r.n)), // その条件を満たした銘柄の、SPYに対する平均の超過リターン（%）
  edge: H.map((_, k) => (ruleDay[lab]?.[k]?.length ? pct(mean(ruleDay[lab][k])) : null)), // 全銘柄の平均との差（%、テスト日ごとの差の平均。t値と同じ物差し）
  win: H.map((_, k) => Math.round((r.w[k] / r.n) * 100)), // SPYを上回った割合（%）
  t: H.map((h, k) => tstat(ruleDay[lab]?.[k] || [], h)), // テスト日ごとの差のt値（期間の重なりを補正）
})).sort((a, b) => (b.edge[2] ?? -99) - (a.edge[2] ?? -99));
const out = {
  generated: new Date().toISOString(), period: [top[0]?.d, top[top.length - 1]?.d], tests: top.length, step: STEP, horizons: H, universe: tick.length,
  top10: {
    ex: H.map((_, k) => pct(mean(top.map((x) => x.ex[k])))),
    fwd: H.map((_, k) => pct(mean(top.map((x) => x.fwd[k])))),
    spy: H.map((_, k) => pct(mean(top.map((x) => x.spy[k])))),
    beat: H.map((_, k) => Math.round((top.filter((x) => x.ex[k] > 0).length / top.length) * 100)),
    vsUni: H.map((_, k) => pct(mean(top.map((x, i) => x.ex[k] - uniAll[i][k])))),
    dd: pct(mean(top.map((x) => x.dd))), worst: pct(Math.min(...top.map((x) => x.worst))),
    t: H.map((h, k) => tstat(top.map((x, i) => x.ex[k] - uniAll[i][k]), h)),
  },
  base: { ex: H.map((_, k) => pct(base.s[k] / base.n)), win: H.map((_, k) => Math.round((base.w[k] / base.n) * 100)) },
  rules,
  recent: top.slice(-6).map((x) => ({ d: x.d, ex20: pct(x.ex[2]), names: x.names })),
  notes: ["決算が近い・IVが高いの減点は、過去時点のデータがないので検証から外した",
    "銘柄は今のS&P500・NASDAQ100の構成銘柄（途中で外れた銘柄は入っていない＝生き残りの偏りがある）",
    "売買コスト・税金は含まない。テスト日は5営業日ごとで、期間が重なるので独立した結果ではない（t値は重なりを補正した目安。±2以上で偶然とは言いにくい）"],
};
fs.writeFileSync(path.join(DATA, "backtest.json"), JSON.stringify(out, null, 1));
console.log(JSON.stringify({ tests: out.tests, period: out.period, top10: out.top10 }, null, 0));
for (const r of rules) console.log(r.rule.padEnd(24), "n", r.n, "差(5/10/20)", r.edge.join(" / "), "勝率", r.win.join("/"), "t", r.t.join("/"));
