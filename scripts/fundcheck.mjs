// ファンダメンタル判定の検証：実際の銘柄データで、改修前（scripts/fundcheck_old.js）と今の判定を比べる
// 使い方: node scripts/fundcheck.mjs [データのフォルダ（既定 site/data）]  → site/data/fundcheck.json
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const DATA = path.resolve(process.argv[2] || path.join(ROOT, "site/data"));
const html = fs.readFileSync(path.join(ROOT, "site/index.html"), "utf8");
function block(start) {
  const i = html.indexOf(start); if (i < 0) throw new Error("見つからない: " + start);
  let j = html.indexOf("{", i), d = 0;
  for (let k = j; k < html.length; k++) { const ch = html[k]; if (ch === "{") d++; else if (ch === "}") { d--; if (!d) return html.slice(i, k + 1); } }
  throw new Error("閉じかっこがない: " + start);
}
const line = (start) => { const i = html.indexOf(start); if (i < 0) throw new Error("見つからない: " + start); return html.slice(i, html.indexOf("\n", i)); };
const code = [line("const sum=a=>"), line("const md=d=>"), line("const pct=(v,d=1)=>"), line("const px=v=>"), line("const oku=b=>"), line("const esc=s=>"),
  line("const surp=(a,e)=>"), line("const dt=s=>"), line("const qlab=d=>"), block("function priceAt(o,d)"), block("function liveF(o)"),
  block("function fundKind(o)"), block("function valCmp(o)"), line("const daysB=(a,b)=>"), block("function fundScore(o)"),
  fs.readFileSync(path.join(ROOT, "scripts/fundcheck_old.js"), "utf8")].join(";\n");
const ctx = { Math, console, Date, S: [], ETFS: [], YOUNG: [], DATES: [], ND: 0, isFinite, Number, String, Array, JSON, Object };
vm.createContext(ctx);
vm.runInContext("var S=[],ETFS=[],YOUNG=[],DATES=[],ND=0;const byT=t=>S.find(o=>o.t===t);" + code +
  "\n;globalThis.setup=(s,d)=>{S=s;DATES=d;ND=d.length};globalThis.run=(o)=>{o.F=liveF(o);return{n:fundScore(o),o:fundScoreOld(o)}};", ctx);

const M = JSON.parse(fs.readFileSync(path.join(DATA, "market.json"), "utf8"));
const D = M.dates.map((d) => new Date(d + "T00:00:00")), ND = D.length;
const S = M.stocks.filter((x) => Array.isArray(x.c) && x.c.length >= 260 && !x.young).map((x) => ({ t: x.t, sector: x.sector, etf: x.etf === 1, div: x.div || [], F: { fwd: (x.lf || {}).fwd } }));
ctx.setup(S, D);
const rows = [];
for (const s of S) {
  if (s.etf) continue;
  let t; try { t = JSON.parse(fs.readFileSync(path.join(DATA, "t", s.t + ".json"), "utf8")); } catch { continue; }
  if (!t.f || !Array.isArray(t.c) || t.c.length !== ND) continue;
  const m = M.stocks.find((x) => x.t === s.t);
  const o = { t: s.t, sector: s.sector, d: D, c: t.c, last: t.c[ND - 1], cap: Math.max((t.f.cap || 0) / 1e9, (m.cap || 0) / 1e9, .5), raw: t.f, ipo: t.ipo | 0 };
  let r; try { r = ctx.run(o); } catch (e) { rows.push({ t: s.t, err: String(e).slice(0, 120) }); continue; }
  const ax = (f) => Object.fromEntries(f.ax.map((a) => [a[0], a[1]]));
  rows.push({ t: s.t, ind: t.f.ind || null, old: r.o.total, oldLab: r.o.lab, new: r.n.total, newLab: r.n.lab, ref: r.n.ref, kind: r.n.kind, W: r.n.W,
    oldAx: ax(r.o), newAx: ax(r.n), why: Object.fromEntries(r.n.ax.filter((a) => a[1] == null).map((a) => [a[0], a[3]])), refs: r.n.refs, bs: t.f.bs || null });
}
const ok = rows.filter((r) => !r.err), cnt = (f) => ok.filter(f).length;
const hi = (v) => v != null && v >= 65;
const summary = {
  n: ok.length, errors: rows.filter((r) => r.err).length,
  old: { scored: cnt((r) => r.old != null), ge65: cnt((r) => hi(r.old)), ge70: cnt((r) => r.old != null && r.old >= 70) },
  new: { scored: cnt((r) => r.new != null), reliable: cnt((r) => r.new != null && !r.ref), ref: cnt((r) => r.ref), none: cnt((r) => r.new == null), ge65reliable: cnt((r) => hi(r.new) && !r.ref), kind: cnt((r) => r.kind) },
  healthScored: cnt((r) => r.newAx["財務健全性"] != null), bsPresent: cnt((r) => r.bs && r.bs.cash != null),
  earnScored: { old: cnt((r) => r.oldAx["決算の質"] != null), new: cnt((r) => r.newAx["決算評価"] != null) },
  growthScored: { old: cnt((r) => r.oldAx["成長性"] != null), new: cnt((r) => r.newAx["成長性"] != null) },
  valScored: { old: cnt((r) => r.oldAx["割安度"] != null), new: cnt((r) => r.newAx["割安性"] != null) },
  // 欠けが多いのに改修前は高得点だった銘柄（改修の狙い）
  oldHighWithGaps: ok.filter((r) => hi(r.old) && Object.values(r.oldAx).filter((v) => v == null).length >= 2).map((r) => ({ t: r.t, old: r.old, new: r.new, newLab: r.newLab })),
  biggestDrop: [...ok].filter((r) => r.old != null && r.new != null).sort((a, b) => (a.new - a.old) - (b.new - b.old)).slice(0, 15).map((r) => ({ t: r.t, old: r.old, new: r.new, lab: r.newLab })),
  biggestRise: [...ok].filter((r) => r.old != null && r.new != null).sort((a, b) => (b.new - b.old) - (a.new - a.old)).slice(0, 15).map((r) => ({ t: r.t, old: r.old, new: r.new, lab: r.newLab })),
};
const out = { asof: M.asof, generated: new Date().toISOString(), summary, rows };
fs.writeFileSync(path.join(DATA, "fundcheck.json"), JSON.stringify(out));
console.log(JSON.stringify(summary, null, 1).slice(0, 3000));
