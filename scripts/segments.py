"""米国企業の決算書類（SEC EDGAR の XBRL）から、部門別の売上を取り出して site/data/segments.json に書く。

- 対象は TICKERS（時価総額の大きい米国の会社）。外国企業（20-F）は四半期の部門データが無いので外す。
- 直近の 10-Q / 10-K を最大 8 件読み、「事業セグメント」の軸（なければ「製品・サービス」の軸）の売上を集める。
- 四半期の値がそのまま無い第4四半期は「通期 − 第3四半期までの累計」で出す。
- 前回と同じ書類しか無い会社は読み直さない（SEC への負荷を小さくするため）。
- SEC のルールに合わせ、User-Agent に連絡先を名乗り、1秒あたりの回数を抑える。
"""
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path
from xml.etree import ElementTree as ET

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data" / "segments.json"
UA = "kabu-lab personal research (starkitamura004@users.noreply.github.com)"
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Encoding": "gzip, deflate"})

TICKERS = """AAPL MSFT NVDA GOOGL AMZN META AVGO TSLA LLY JPM V MA WMT ORCL XOM UNH COST NFLX HD PG
JNJ ABBV BAC CRM KO CVX AMD MRK CSCO PEP TMO ADBE MCD IBM GE QCOM TXN INTU AMGN ISRG
CAT DIS VZ T NOW PLTR MU AMAT LRCX GS UBER BKNG PM HON RTX LOW PFE AXP SPGI NEE""".split()

REV_CONCEPTS = [
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "SalesRevenueNet",
]
AXES = ["StatementBusinessSegmentsAxis", "ProductOrServiceAxis"]
SKIP = re.compile(r"eliminat|intersegment|corporate|reconcil|consolidat|adjust|unallocated|allother|other.*segment.*elim", re.I)

_last = [0.0]


def get(url, **kw):
    """SEC への取得（1秒に最大5回まで）。"""
    wait = 0.21 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    for k in range(3):
        try:
            r = S.get(url, timeout=30, **kw)
            if r.status_code == 200:
                return r
            print("  SEC", r.status_code, url[:90], flush=True)
            if r.status_code in (403, 429):
                time.sleep(2 + k * 3)
                continue
            return None
        except requests.RequestException as e:
            print("  SEC 接続エラー", type(e).__name__, url[:90], flush=True)
            time.sleep(1 + k)
    return None


def local(tag):
    return tag.split("}", 1)[-1]


def parse_instance(xml_bytes, lab):
    """インスタンス文書から、1つの軸だけを持つ売上の値を集める。"""
    root = ET.fromstring(xml_bytes)
    ctx = {}
    for c in root.iter():
        if local(c.tag) != "context":
            continue
        cid = c.get("id")
        start = end = None
        mem = []
        for e in c.iter():
            n = local(e.tag)
            if n == "startDate":
                start = e.text.strip()
            elif n == "endDate":
                end = e.text.strip()
            elif n == "explicitMember":
                mem.append((e.get("dimension", ""), (e.text or "").strip()))
            elif n == "typedMember":
                mem.append(("typed", "typed"))
        if start and end:
            ctx[cid] = (start, end, mem)
    facts = []  # (concept, axis, member, start, end, value)
    for f in root:
        n = local(f.tag)
        if n not in REV_CONCEPTS:
            continue
        c = ctx.get(f.get("contextRef"))
        if not c or not f.text:
            continue
        start, end, mem = c
        try:
            v = float(f.text)
        except ValueError:
            continue
        if not mem:
            facts.append((n, "", "", start, end, v))
        elif len(mem) == 1:
            ax = mem[0][0].split(":")[-1]
            if ax in AXES:
                facts.append((n, ax, mem[0][1], start, end, v))
    return facts


def parse_labels(xml_bytes):
    """ラベル文書から、部門の名前（"Data Center [Member]" → "Data Center"）を作る。"""
    out = {}
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return out
    locs, labs, arcs = {}, {}, []
    XL = "{http://www.w3.org/1999/xlink}"
    for e in root.iter():
        n = local(e.tag)
        if n == "loc":
            href = e.get(XL + "href", "")
            locs[e.get(XL + "label")] = href.split("#")[-1]
        elif n == "label":
            role = e.get(XL + "role", "")
            if role.endswith("/label") or role.endswith("terseLabel"):
                labs.setdefault(e.get(XL + "label"), []).append((role.endswith("terseLabel"), (e.text or "").strip()))
        elif n == "labelArc":
            arcs.append((e.get(XL + "from"), e.get(XL + "to")))
    for fr, to in arcs:
        el = locs.get(fr)
        if not el or to not in labs:
            continue
        cands = sorted(labs[to], key=lambda x: not x[0])  # terse を優先
        out[el.replace("_", ":", 1)] = cands[0][1]
    return out


def nice(member, labels):
    lab = labels.get(member)
    if not lab:
        raw = member.split(":")[-1]
        raw = re.sub(r"(Segment)?Member$", "", raw)
        lab = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", raw)
    lab = re.sub(r"\s*\[Member\]\s*$", "", lab)
    lab = re.sub(r"\s+(Segment|Reportable Segment|Operating Segment)s?$", "", lab, flags=re.I)
    return lab.strip()


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def build_quarters(facts, labels):
    """集めた値から、四半期ごとの部門別売上を作る。"""
    best = None
    for ax in AXES:
        for con in REV_CONCEPTS:
            rows = [f for f in facts if f[1] == ax and f[0] == con and not SKIP.search(f[2])]
            if not rows:
                continue
            mems = {f[2] for f in rows}
            if len(mems) < 2 or len(mems) > 12:
                continue
            score = (len({(f[3], f[4]) for f in rows}), len(mems))
            if best is None or score > best[0]:
                best = (score, ax, con, rows)
        if best:
            break  # 事業セグメントの軸で取れたら、製品の軸は見ない
    if not best:
        return None
    _, ax, con, rows = best
    tot = {(f[3], f[4]): f[5] for f in facts if f[1] == "" and f[0] == con}
    val = {}
    for _, _, m, s, e, v in rows:
        val[(m, s, e)] = v
    mems = sorted({k[0] for k in val})
    q = {}  # end -> {member: value}
    # 1) そのままの四半期（80〜100日）
    for (m, s, e), v in val.items():
        if 80 <= days(s, e) <= 100:
            q.setdefault(e, {})[m] = v
    # 2) 第4四半期 = 通期 − 9か月累計
    for (m, s, e), v in val.items():
        if 350 <= days(s, e) <= 380:
            for (m2, s2, e2), v2 in val.items():
                if m2 == m and s2 == s and 260 <= days(s2, e2) <= 285:
                    q.setdefault(e, {}).setdefault(m, v - v2)
    ends = sorted(q)[-8:]
    out = []
    for e in ends:
        d = q[e]
        if len(d) < max(2, len(mems) - 1):
            continue
        items = {m: d.get(m) for m in mems}
        s_ = sum(v for v in items.values() if v and v > 0)
        if s_ <= 0:
            continue
        t = None
        for (s, e2), v in tot.items():
            if e2 == e and 80 <= days(s, e2) <= 100:
                t = v
        out.append({"end": e, "v": {nice(m, labels): round(v / 1e6, 1) for m, v in items.items() if v and v > 0},
                    "total": round(t / 1e6, 1) if t else None})
    if len(out) < 2:
        return None
    # 部門の合計が会社の売上と大きく食い違う場合は使わない（別の切り口が混ざっている可能性）
    last = out[-1]
    if last["total"]:
        ssum = sum(last["v"].values())
        if not (0.85 <= ssum / last["total"] <= 1.15):
            return None
    return {"axis": "segment" if ax == "StatementBusinessSegmentsAxis" else "product", "concept": con, "q": out}


def filing_files(cik, acc):
    """書類の中の、インスタンス文書とラベル文書の場所を探す。"""
    base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}"
    r = get(base + "/index.json")
    if not r:
        return None, None
    names = [x["name"] for x in r.json().get("directory", {}).get("item", [])]
    inst = next((n for n in names if n.endswith("_htm.xml")), None)
    if not inst:
        inst = next((n for n in names if n.endswith(".xml") and not re.search(r"(_cal|_def|_lab|_pre|FilingSummary|MetaLinks)", n)), None)
    lab = next((n for n in names if n.endswith("_lab.xml")), None)
    return (base + "/" + inst if inst else None), (base + "/" + lab if lab else None)


def main():
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8")).get("items", {})
        except Exception:
            old = {}
    r = get("https://www.sec.gov/files/company_tickers.json")
    if not r:
        print("SEC の銘柄一覧を取れませんでした", flush=True)
        return 0
    cmap = {v["ticker"].upper(): str(v["cik_str"]).zfill(10) for v in r.json().values()}
    items, ok, skip = {}, 0, 0
    for t in TICKERS:
        cik = cmap.get(t.replace(".", "-"))
        if not cik:
            print(t, "CIKなし", flush=True)
            continue
        sub = get(f"https://data.sec.gov/submissions/CIK{cik}.json")
        if not sub:
            if t in old:
                items[t] = old[t]
            continue
        rec = sub.json().get("filings", {}).get("recent", {})
        fl = [(rec["accessionNumber"][i], rec["form"][i], rec["reportDate"][i])
              for i in range(len(rec.get("form", []))) if rec["form"][i] in ("10-Q", "10-K")][:8]
        if not fl:
            print(t, "10-Q/10-Kなし", flush=True)
            continue
        if t in old and old[t].get("acc") == fl[0][0]:
            items[t] = old[t]
            skip += 1
            continue
        facts, labels = [], {}
        for k, (acc, form, rd) in enumerate(fl):
            inst, lab = filing_files(cik, acc)
            if not inst:
                continue
            x = get(inst)
            if not x:
                continue
            try:
                facts += parse_instance(x.content, labels)
            except ET.ParseError:
                continue
            if k == 0 and lab:
                y = get(lab)
                if y:
                    labels = parse_labels(y.content)
        res = build_quarters(facts, labels)
        if res:
            res["acc"] = fl[0][0]
            res["asof"] = fl[0][2]
            items[t] = res
            ok += 1
            print(t, "OK", res["axis"], len(res["q"]), "期", list(res["q"][-1]["v"].keys()), flush=True)
        else:
            print(t, "部門別の売上を取り出せず", flush=True)
            if t in old:
                items[t] = old[t]
    OUT.write_text(json.dumps({"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                               "source": "SEC EDGAR（XBRL）", "unit": "百万ドル", "items": items},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"部門別売上：新しく取れた {ok} 社、前回のまま {skip} 社、合計 {len(items)} / {len(TICKERS)} 社", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
