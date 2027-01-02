#!/usr/bin/env python3
"""毎朝の株価・業績データを Yahoo Finance（yfinance）から取得して site/data/ に書き出す。

対象：S&P500 と NASDAQ100 の構成銘柄（Wikipedia から毎回取得）＋ watchlist.txt の追加銘柄。

書き出すファイル
  site/data/market.json   … 全銘柄の直近260日の終値・出来高と、軽い業績指標（ヒートマップ・朝レポ用）
  site/data/t/<銘柄>.json … 1銘柄の3年分の四本値と決算（銘柄を開いたときに読む）
  site/data/fund.json     … 決算データの保存用（次回の取得で使い回す）

決算データは、銘柄ごとに週1回と決算発表の前後だけ取り直す（取得先に負担をかけないため）。
GitHub Actions から毎朝実行される。手元で試すときは:
    pip install -r requirements.txt
    python scripts/fetch.py
"""
import datetime as dt
import hashlib
import io
import json
import math
import os
import pathlib
import re
import sys
import time
import traceback
import urllib.request
import zlib

import pandas as pd
import requests
import yfinance as yf

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data"
INDEX = "SPY"  # RSライン（市場との比較）に使う指数ETF
MKT_DAYS = 260  # market.json に入れる日数（200日線・52週高値の計算に足りる長さ）
IV_TOP = 200  # オプションIVを取る銘柄数（時価総額の大きい順）＋追加銘柄
NEWS_TOP = 150  # 銘柄ごとのニュースを取る銘柄数（時価総額の大きい順）＋追加銘柄・ETF
NEWS_BUDGET = 300  # 銘柄ごとのニュース取得にかける最大秒数
UA = {"User-Agent": "Mozilla/5.0 (kabu-lab; personal research)"}

# 日本語の短い表示名（無い銘柄は英語の社名）
JA_NAME = {"NVDA": "NVIDIA", "AVGO": "Broadcom", "TSM": "TSMC", "AMD": "AMD", "MU": "Micron", "INTC": "Intel",
           "MSFT": "Microsoft", "AAPL": "Apple", "GOOGL": "Alphabet", "GOOG": "Alphabet (C)", "META": "Meta",
           "AMZN": "Amazon", "TSLA": "Tesla", "BRK.B": "Berkshire", "JPM": "JPMorgan", "LLY": "Eli Lilly"}
FALLBACK = ["NVDA", "AVGO", "TSM", "AMD", "MU", "INTC", "QCOM", "AMAT", "TXN", "LRCX", "ARM", "KLAC", "ADI", "MRVL",
            "MSFT", "PLTR", "ORCL", "CRM", "SHOP", "NOW", "INTU", "ADBE", "PANW", "CRWD", "SNOW", "AAPL", "CSCO",
            "IBM", "ANET", "DELL", "GOOGL", "META", "NFLX", "TMUS", "DIS", "T", "VZ", "AMZN", "TSLA", "HD", "MCD",
            "UBER", "BKNG", "TJX", "LOW", "NKE", "SBUX", "WMT", "COST", "PG", "KO", "PM", "PEP", "MDLZ", "CL",
            "BRK.B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "AXP", "C", "BLK", "SCHW", "SPGI", "LLY", "JNJ",
            "ABBV", "UNH", "MRK", "ABT", "TMO", "ISRG", "AMGN", "PFE", "DHR", "GILD", "VRTX", "GE", "CAT", "RTX",
            "GEV", "BA", "ETN", "HON", "UNP", "DE", "LMT", "UPS", "XOM", "CVX", "COP", "EOG", "NEE", "CEG", "SO",
            "DUK", "VST", "LIN", "SHW", "APD", "FCX", "PLD", "WELL", "AMT", "EQIX"]

GICS = {"Communication Services": "通信・ネット", "Consumer Discretionary": "一般消費", "Consumer Staples": "生活必需品",
        "Financials": "金融", "Health Care": "ヘルスケア", "Industrials": "資本財", "Energy": "エネルギー",
        "Utilities": "公益", "Materials": "素材", "Real Estate": "不動産"}
YSEC = {"Healthcare": "ヘルスケア", "Telecommunications": "通信・ネット", "Financial Services": "金融", "Consumer Cyclical": "一般消費",
        "Communication Services": "通信・ネット", "Industrials": "資本財", "Consumer Defensive": "生活必需品",
        "Energy": "エネルギー", "Utilities": "公益", "Real Estate": "不動産", "Basic Materials": "素材"}


def sector_ja(sector, sub=""):
    """GICS または Yahoo のセクター名を、画面の13区分に直す。"""
    sub = sub if isinstance(sub, str) else ""
    sector = sector if isinstance(sector, str) else ""
    if sector in ("Information Technology", "Technology"):
        if "Semiconductor" in sub:
            return "半導体"
        if any(k in sub for k in ("Software", "IT Consulting", "Internet", "Data Processing", "Information Technology Services", "Computer Services")):
            return "ソフトウェア"
        return "ハードウェア"
    return GICS.get(sector) or YSEC.get(sector) or "資本財"


def r(x, nd=2):
    """数値を丸める。NaN・無限大・変換できない値は None。"""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return round(x, nd)


def ysym(t):
    """Yahooの表記に直す。種類株（BRK.B）は BRK-B、取引所の印（7203.T など）はそのまま。"""
    return t.replace(".", "-") if re.fullmatch(r"[A-Z]+\.[ABC]", t) else t


def get_json(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as res:
            return json.load(res)
    except Exception as e:
        print(f"読み込めません {url}: {e}", file=sys.stderr)
        return None


def mirror_published(base, old_mkt):
    """公開中の株価データ一式を site/data に置き直す（取得した株価が古いとき用）"""
    from concurrent.futures import ThreadPoolExecutor
    (OUT / "t").mkdir(parents=True, exist_ok=True)
    for f in OUT.glob("t/*.json"):
        f.unlink()
    names = ["fund.json", "ivhist.json", "floors.json", "sectors.json"]
    names += [f"t/{m['t']}.json" for m in old_mkt.get("stocks", []) if m.get("t")]

    def one(n):
        d = get_json(base + n)
        if d is None:
            return n
        (OUT / n).write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return None

    with ThreadPoolExecutor(8) as ex:
        miss = [n for n in ex.map(one, names) if n]
    (OUT / "market.json").write_text(json.dumps(old_mkt, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"公開中のデータを置き直しました（読めなかったもの {len(miss)} 件）")
    return len(miss) <= max(5, len(names) // 50)


def site_base():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        return None
    owner, name = repo.split("/", 1)
    return f"https://{owner.lower()}.github.io/{name}/data/"


def wiki_tables(url):
    html = requests.get(url, headers=UA, timeout=60).text
    return pd.read_html(io.StringIO(html))


def build_universe():
    """S&P500・NASDAQ100・ウォッチリストの銘柄 → {ティッカー: {name, sector, ix}}"""
    uni = {}
    try:
        df = next(t for t in wiki_tables("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies") if "Symbol" in t.columns)
        for _, x in df.iterrows():
            t = str(x["Symbol"]).strip().upper()
            uni[t] = {"name": str(x["Security"]), "sector": sector_ja(x["GICS Sector"], x.get("GICS Sub-Industry", "")), "ix": "s"}
    except Exception:
        traceback.print_exc()
    try:
        cands, tabs = [], []
        for page in ("List_of_NASDAQ-100_companies", "List_of_Nasdaq-100_companies", "Nasdaq-100"):  # 構成銘柄の表は別ページに移ることがある
            try:
                res = requests.get("https://en.wikipedia.org/wiki/" + page, headers=UA, timeout=60)
                if res.status_code != 200:
                    continue
                tabs = pd.read_html(io.StringIO(res.text))
            except Exception:
                continue
            for t in tabs:  # 見出しが2段の表は下の段の名前にそろえる
                t.columns = [str(c[-1] if isinstance(c, tuple) else c).strip() for c in t.columns]
            cands = [t for t in tabs if any(c in ("Ticker", "Symbol", "Ticker symbol") for c in t.columns) and len(t) >= 90]
            if cands:
                break
        if not cands:
            print("NASDAQ100の表が見つかりません:", [(list(t.columns)[:6], len(t)) for t in tabs if len(t) >= 50], file=sys.stderr)
        df = max(cands, key=len)
        col = lambda *names: next((c for c in names if c in df.columns), None)
        tc, nc = col("Ticker", "Symbol", "Ticker symbol"), col("Company", "Security", "Name")
        sc, bc = col("GICS Sector", "ICB Industry", "Sector", "Industry"), col("GICS Sub-Industry", "ICB Subsector", "Subsector")
        for _, x in df.iterrows():
            t = str(x[tc]).strip().upper().replace("-", ".")
            if t in uni:
                uni[t]["ix"] += "n"
            else:
                sec = sector_ja(x[sc], x[bc] if bc else "") if sc else None
                uni[t] = {"name": str(x[nc]) if nc else t, "sector": sec, "ix": "n"}
        print(f"NASDAQ100 {len(df)} 銘柄", flush=True)
    except Exception:
        traceback.print_exc()
    if len(uni) < 300:  # 取得に失敗したときの予備
        print("構成銘柄の取得に失敗したため、予備の銘柄リストを使います", file=sys.stderr)
        for t in FALLBACK:
            uni.setdefault(t, {"name": t, "sector": None, "ix": "s"})
    wl = ROOT / "watchlist.txt"
    if wl.exists():
        for line in wl.read_text(encoding="utf-8").splitlines():
            t = line.split("#")[0].strip().upper()
            if re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,11}", t or ""):
                uni.setdefault(t, {"name": t, "sector": None, "ix": ""})
                uni[t]["ix"] += "w"
    for t, v in uni.items():
        if t in JA_NAME:
            v["name"] = JA_NAME[t]
    return uni


def prices(tickers, young_ok=()):
    """3年分の日足。指数ETFの取引日にそろえる。"""
    frames, dates, idx = {}, None, None
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        df = yf.download([ysym(t) for t in chunk] + [INDEX], period="3y", interval="1d", auto_adjust=True,
                         actions=True, group_by="ticker", threads=True, progress=False)  # 配当・株式分割も一緒に取る
        if dates is None:
            ix = df[INDEX].dropna(subset=["Close"])
            dates, idx = ix.index, [r(v) for v in ix["Close"]]
        for t in chunk:
            try:
                frames[t] = df[ysym(t)].reindex(dates)
            except Exception:
                print(f"skip {t}: 株価なし", file=sys.stderr)
    out = {}
    for t, d in frames.items():
        valid = d["Close"].notna()
        if valid.sum() < (5 if t in young_ok else 300):  # 指標の計算に1年以上の日足が必要（ウォッチリストの新規上場株は5日から）
            print(f"skip {t}: データが足りない（{int(valid.sum())}日）", file=sys.stderr)
            continue
        ipo = int(valid.values.argmax())  # 上場が3年より最近の銘柄は、最初の取引日の位置
        last = int(len(valid) - 1 - valid.values[::-1].argmax())  # 最後に株価が取れた日の位置（その後は前日の値で埋めている）
        d0 = d  # 埋める前（配当・分割はその日だけの値なので、埋めた後のものは使わない）
        d = d.ffill().bfill()
        out[t] = {k: [r(v) for v in d[c]] for k, c in (("o", "Open"), ("h", "High"), ("l", "Low"), ("c", "Close"))}
        vol = [r(v / 1e6, 2) for v in d["Volume"].fillna(0)]  # 百万株
        out[t]["v"] = [0 if i < ipo else v for i, v in enumerate(vol)]
        out[t]["ipo"] = ipo
        out[t]["last"] = last
        # 株式分割（[日付, 比率]。2なら1株→2株）と配当（[権利落ち日, 1株あたり]。分割調整後の値）
        try:
            sp = d0["Stock Splits"] if "Stock Splits" in d0 else None
            out[t]["spl"] = [[dates[i].strftime("%Y-%m-%d"), r(float(v), 4)] for i, v in enumerate(sp.fillna(0)) if v and v > 0] if sp is not None else []
            dv = d0["Dividends"] if "Dividends" in d0 else None
            out[t]["div"] = [[dates[i].strftime("%Y-%m-%d"), r(float(v), 4)] for i, v in enumerate(dv.fillna(0)) if v and v > 0] if dv is not None else []
        except Exception:
            out[t]["spl"], out[t]["div"] = [], []
    return dates, idx, out


def row(df, *names):
    if df is None or getattr(df, "empty", True):
        return None
    for n in names:
        if n in df.index:
            return df.loc[n]
    return None


def cell(series, col, scale=1.0, nd=3):
    if series is None or col not in series.index:
        return None
    v = series[col]
    return None if pd.isna(v) else r(float(v) / scale, nd)


def _bs(S, K, T, v, call, rate=0.04):
    if v <= 0 or T <= 0:
        return max(0.0, S - K) if call else max(0.0, K - S)
    d1 = (math.log(S / K) + (rate + v * v / 2) * T) / (v * math.sqrt(T))
    d2 = d1 - v * math.sqrt(T)
    N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    return S * N(d1) - K * math.exp(-rate * T) * N(d2) if call else K * math.exp(-rate * T) * N(-d2) - S * N(-d1)


def _iv(S, K, T, prc, call):
    """オプションの値段から逆算したIV（二分法）。求まらなければ None。"""
    lo, hi = 0.01, 5.0
    if not (_bs(S, K, T, lo, call) < prc < _bs(S, K, T, hi, call)):
        return None
    for _ in range(60):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if _bs(S, K, T, m, call) < prc else (lo, m)
    return (lo + hi) / 2


def _px(row, now):
    """オプション1つの値段：売値と買値があれば中間、なければ直近の約定値（4日以内のものだけ）。"""
    b, a = float(row.get("bid") or 0), float(row.get("ask") or 0)
    if b > 0 and a > 0:
        return (b + a) / 2, (a - b) / ((b + a) / 2)
    l, ts = float(row.get("lastPrice") or 0), row.get("lastTradeDate")
    try:
        fresh = ts is not None and (now - pd.Timestamp(ts).tz_convert("UTC")).days <= 4
    except Exception:
        fresh = False
    return (l, None) if l > 0 and fresh else (None, None)


def implied_vol(t, price, ed=None):
    """約1か月先の満期で、現在値に近い行使価格のコール・プットから逆算したIV平均（年率%）と、
    同じ満期でのコール・デビット・スプレッドの目安（買い＝現在値付近、売り＝+1σ付近）。
    市場が閉まっている時間は売値・買値が0になるので、そのときは直近の約定値を使う。"""
    try:
        tk = yf.Ticker(ysym(t))
        exps = tk.options
        if not exps:
            return None, None
        today = dt.date.today()
        now = pd.Timestamp.now(tz="UTC")
        days = lambda e: (dt.date.fromisoformat(e) - today).days
        monthly = lambda e: dt.date.fromisoformat(e).weekday() == 4 and 15 <= dt.date.fromisoformat(e).day <= 21
        # 取引の多い月次（第3金曜）で、3〜7週間先のものを優先。なければ25日以上先の最初の満期
        exp = next((e for e in exps if monthly(e) and 21 <= days(e) <= 50), None) \
            or next((e for e in exps if days(e) >= 25), exps[-1])
        dte = (dt.date.fromisoformat(exp) - today).days
        if dte <= 0:
            return None, None
        T = dte / 365
        ch = tk.option_chain(exp)
        vals = []
        for side, call in ((ch.calls, True), (ch.puts, False)):
            near = side.iloc[(side["strike"] - price).abs().argsort()[:2]]
            for _, row in near.iterrows():
                prc, _ = _px(row, now)
                v = _iv(price, float(row["strike"]), T, prc, call) if prc else None
                if v and 0.03 < v < 4:
                    vals.append(v)
        if len(vals) < 2:
            return None, None
        iv = r(sum(vals) / len(vals) * 100, 1)
        sp = None
        em = price * iv / 100 * math.sqrt(T)  # 満期までの予想の値動き幅（±1σ）
        c = ch.calls.reset_index(drop=True)
        k1 = c.iloc[(c["strike"] - price).abs().argsort()[:1]].iloc[0]
        up = c[c["strike"] > k1["strike"]]
        if len(up):
            k2 = up.iloc[(up["strike"] - (price + em)).abs().argsort()[:1]].iloc[0]
            (m1, b1), (m2, b2) = _px(k1, now), _px(k2, now)
            w = float(k2["strike"] - k1["strike"])
            if m1 and m2 and 0 < m1 - m2 < w:
                oi = min(int(k1.get("openInterest") or 0), int(k2.get("openInterest") or 0))
                sp = {"x": exp, "d": dte, "em": r(em, 2), "k1": float(k1["strike"]), "k2": float(k2["strike"]),
                      "db": r(m1 - m2, 2), "oi": oi,
                      "ba": r(max(b1, b2) * 100, 0) if b1 is not None and b2 is not None else None,
                      **({"ex": 1} if ed and today <= dt.date.fromisoformat(ed) <= dt.date.fromisoformat(exp) else {})}
        return iv, sp
    except Exception:
        return None, None


def health(tk):
    """財務の健全性：直近四半期末の現金・有利子負債・自己資本と、直近12か月のEBITDA（10億ドル単位）。"""
    bs = {}
    qb = tk.quarterly_balance_sheet
    if qb is not None and not qb.empty:
        col = sorted(qb.columns)[-1]

        def bv(*names):
            for nm in names:
                if nm in qb.index and not pd.isna(qb.loc[nm, col]):
                    return float(qb.loc[nm, col]) / 1e9
            return None
        bs["d"] = col.strftime("%Y-%m-%d")
        bs["cash"] = r(bv("Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents",
                          "Cash Financial"), 3)
        debt = bv("Total Debt")
        if debt is None:
            parts = [bv("Long Term Debt And Capital Lease Obligation", "Long Term Debt"),
                     bv("Current Debt And Capital Lease Obligation", "Current Debt")]
            if any(v is not None for v in parts):
                debt = sum(v or 0 for v in parts)
            elif bv("Total Liabilities Net Minority Interest") is not None:
                debt, bs["d0"] = 0.0, 1  # 決算書に借入の行がない＝借入なしとして扱う（画面にその旨を出す）
        bs["debt"] = r(debt, 3)
        bs["eq"] = r(bv("Stockholders Equity", "Common Stock Equity"), 3)
    qi = tk.quarterly_income_stmt
    eb = row(qi, "EBITDA", "Normalized EBITDA")
    if eb is None:
        oi, da = row(qi, "Operating Income", "EBIT"), row(qi, "Reconciled Depreciation", "Depreciation And Amortization In Income Statement")
        if oi is not None and da is not None:
            eb = oi + da
    if eb is not None:
        v = [float(eb[c]) for c in sorted(eb.index, reverse=True) if not pd.isna(eb[c])]
        if len(v) >= 4:
            bs["ebitda"] = r(sum(v[:4]) / 1e9, 3)
    return bs


def fundamentals(t):
    tk = yf.Ticker(ysym(t))
    f = {}
    info = {}
    try:
        info = tk.info or {}
    except Exception:
        traceback.print_exc()
    f["name"] = info.get("shortName")
    f["sec"] = sector_ja(info.get("sector"), info.get("industry")) if info.get("sector") else None
    f["ind"] = info.get("industry")
    f["sum"] = (info.get("longBusinessSummary") or "")[:900]
    f["etf"] = info.get("quoteType") == "ETF"
    f["cap"] = info.get("marketCap") or (info.get("totalAssets") if f["etf"] else None)
    f["shares"] = info.get("sharesOutstanding")
    f["pe"] = {"t": r(info.get("trailingPE")), "f": r(info.get("forwardPE"))}
    f["an"] = {"n": info.get("numberOfAnalystOpinions"),
               "mean": r(info.get("targetMeanPrice")), "med": r(info.get("targetMedianPrice")),
               "lo": r(info.get("targetLowPrice")), "hi": r(info.get("targetHighPrice")),
               "rt": r(info.get("recommendationMean"))}

    # 四半期決算（売上・粗利・EPS・フリーCF）
    q = []
    try:
        qi, qc = tk.quarterly_income_stmt, tk.quarterly_cashflow
        rev = row(qi, "Total Revenue", "Operating Revenue")
        gp = row(qi, "Gross Profit")
        cor = row(qi, "Cost Of Revenue", "Reconciled Cost Of Revenue")
        if rev is not None and cor is not None:  # 粗利の行が欠けている期は「売上 − 売上原価」で補う
            alt = rev - cor
            gp = alt if gp is None else gp.combine_first(alt)
        eps = row(qi, "Diluted EPS", "Basic EPS")
        fcf = row(qc, "Free Cash Flow")
        ocf, capex = row(qc, "Operating Cash Flow", "Cash Flow From Continuing Operating Activities"), row(qc, "Capital Expenditure")
        if ocf is not None and capex is not None:  # フリーCFの行が欠けている期は「営業CF − 設備投資」で補う
            alt = ocf - capex.abs()
            fcf = alt if fcf is None else fcf.combine_first(alt)
        if rev is not None:
            for col in sorted(rev.index):
                if pd.isna(rev[col]):
                    continue
                q.append({"d": col.strftime("%Y-%m-%d"), "rev": cell(rev, col, 1e9), "gp": cell(gp, col, 1e9),
                          "eps": cell(eps, col, 1, 2), "fcf": cell(fcf, col, 1e9)})
    except Exception:
        traceback.print_exc()

    # 決算発表日と、調整後EPS・発表前の市場予想EPS
    f["ed"] = None
    try:
        ed = tk.get_earnings_dates(limit=16)
        if ed is not None and not ed.empty:
            tz = ed.index.tz
            now = pd.Timestamp.now(tz=tz)
            fut = [i for i in ed.index if i > now]
            if fut:
                f["ed"] = min(fut).strftime("%Y-%m-%d")
            past = ed[ed.index <= now].sort_index()
            if len(past):
                f["led"] = past.index[-1].strftime("%Y-%m-%d")  # 直近の決算発表日
            for x in q:
                qe = pd.Timestamp(x["d"])
                qe = qe.tz_localize(tz) if tz is not None else qe
                m = past[(past.index > qe) & (past.index < qe + pd.Timedelta(days=100))]
                if len(m):
                    x["rd"] = m.index[0].strftime("%Y-%m-%d")
                    if "Reported EPS" in m.columns:
                        x["adj"] = r(m["Reported EPS"].iloc[0])
                    if "EPS Estimate" in m.columns:
                        x["eest"] = r(m["EPS Estimate"].iloc[0])
    except Exception:
        traceback.print_exc()
    f["q"] = q

    # 年次決算
    a = []
    try:
        ai = tk.income_stmt
        rev = row(ai, "Total Revenue", "Operating Revenue")
        eps = row(ai, "Diluted EPS", "Basic EPS")
        if rev is not None:
            for col in sorted(rev.index):
                if not pd.isna(rev[col]):
                    a.append({"d": col.strftime("%Y-%m-%d"), "rev": cell(rev, col, 1e9), "eps": cell(eps, col, 1, 2)})
    except Exception:
        traceback.print_exc()
    f["a"] = a

    # アナリスト予想（今期・来期・今の四半期）
    est = {}
    try:
        re_, ee = tk.revenue_estimate, tk.earnings_estimate
        for k in ("0q", "0y", "+1y"):
            if re_ is not None and not re_.empty and k in re_.index:
                est["rev" + k] = r(float(re_.loc[k, "avg"]) / 1e9, 3)
            if ee is not None and not ee.empty and k in ee.index:
                est["eps" + k] = r(ee.loc[k, "avg"])
    except Exception:
        traceback.print_exc()
    f["est"] = est
    try:
        f["bs"] = health(tk)
    except Exception:
        traceback.print_exc()
    return f


def month_key(d):
    return d.strftime("%Y-%m")


def log_estimates(f, elog):
    """未発表の四半期（直近決算の3か月後）の売上予想を記録し、発表済みの四半期に予想を付ける。"""
    elog = dict(elog or {})
    q = f.get("q") or []
    rev0q = (f.get("est") or {}).get("rev0q")
    led = f.get("led")
    # 決算発表のあと、Yahoo の「今の四半期の予想」は次の四半期に切り替わるのに、四半期の実績表はしばらく古いまま。
    # その間に記録すると、次の四半期の予想を発表済みの四半期に付けてしまうので、実績表が追いつくまで記録しない。
    lag = bool(q and led and (pd.Timestamp(led) - pd.Timestamp(q[-1]["d"])).days > 75)
    val = lambda e: e.get("v") if isinstance(e, dict) else e
    if q and rev0q and not lag:
        k = month_key(pd.Timestamp(q[-1]["d"]) + pd.offsets.MonthEnd(3))  # 予想の対象期（期末の月）
        if val(elog.get(k)) != rev0q or not isinstance(elog.get(k), dict):
            elog[k] = {"v": rev0q, "at": dt.date.today().isoformat()}  # 値と、発表前に取得した日
    # 過去にその誤りで上書きされた記録（隣の四半期とまったく同じ値）は消す
    ks = sorted(elog)
    for a, b in zip(ks, ks[1:]):
        if val(elog.get(a)) is not None and val(elog.get(a)) == val(elog.get(b)):
            elog.pop(a, None)
    for x in q:
        x.pop("rest", None)
        x.pop("rat", None)
        d = pd.Timestamp(x["d"])
        for k in (month_key(d), month_key(d + pd.offsets.MonthEnd(1)), month_key(d - pd.offsets.MonthEnd(1))):
            if k in elog:
                x["rest"] = val(elog[k])  # 発表前に記録した売上予想（十億ドル）
                if isinstance(elog[k], dict) and elog[k].get("at"):
                    x["rat"] = elog[k]["at"]  # その予想を取得した日
                break
    f["elog"] = dict(sorted(elog.items())[-12:])


def ivrank(h):
    """過去の記録の中で、今のIVがどの位置か（0＝最低、100＝最高）。記録が20日未満なら None。"""
    if not h or len(h) < 20:
        return None
    v = [x[1] for x in h]
    lo, hi = min(v), max(v)
    return {"r": round((v[-1] - lo) / (hi - lo) * 100) if hi > lo else 50, "n": len(v)}


PERIODS = [("d1", "前日比", 1), ("w1", "1週間", 5), ("m1", "1か月", 21), ("m3", "3か月", 63), ("ytd", "年初来", None)]


def sector_perf(market, dates):
    """セクター別の騰落率（時価総額加重）。前日比・1週間・1か月・3か月・年初来。
    S&P500 と NASDAQ100 のそれぞれで計算し、全体（加重平均）も付ける。"""
    ds = [d.strftime("%Y-%m-%d") for d in dates]
    nd = len(ds)
    last_y = ds[-1][:4]
    ytd_i = max((i for i, d in enumerate(ds) if d[:4] < last_y), default=None)  # 前年の最終営業日

    def ret(m, key, n):
        c = m["c"]
        off = nd - len(c)
        j = (nd - 1 - n) if n else ytd_i
        if j is None or j - off < 0 or not c[j - off] or not c[-1]:
            return None
        return c[-1] / c[j - off] - 1

    out = {}
    for ix, label in (("s", "S&P500"), ("n", "NASDAQ100")):
        M = [m for m in market if not m.get("etf") and ix in (m.get("ix") or "") and m.get("cap") and len(m["c"]) > 1]
        rows = []
        for sec in sorted({m["sector"] for m in M}):
            g = [m for m in M if m["sector"] == sec]
            row = {"sector": sec, "n": len(g), "cap": round(sum(m["cap"] for m in g) / 1e9, 1)}
            for key, _, n in PERIODS:
                v = [(ret(m, key, n), m["cap"]) for m in g]
                v = [(a, w) for a, w in v if a is not None]
                row[key] = round(sum(a * w for a, w in v) / sum(w for _, w in v) * 100, 2) if v else None
            rows.append(row)
        tot = {"sector": "全体", "n": len(M), "cap": round(sum(m["cap"] for m in M) / 1e9, 1)}
        for key, _, n in PERIODS:
            v = [(ret(m, key, n), m["cap"]) for m in M]
            v = [(a, w) for a, w in v if a is not None]
            tot[key] = round(sum(a * w for a, w in v) / sum(w for _, w in v) * 100, 2) if v else None
        out[ix] = {"label": label, "total": tot, "rows": sorted(rows, key=lambda r: -r["cap"])}
    return {"asof": ds[-1], "ytd_base": ds[ytd_i] if ytd_i is not None else None,
            "method": "構成銘柄の騰落率を時価総額で加重平均（セクターはマイ株ラボの分類）",
            "periods": [{"key": k, "label": l, "days": n} for k, l, n in PERIODS], **out}


def floor_levels(p, n):
    """下値の目安：直近の移動平均・60日安値・52週安値と、過去1年の押し目の安値（支持線の候補）を今の株価の下から3つ。"""
    c, l = p["c"], p["l"]
    i0 = max(p.get("ipo", 0), n - 252)
    last = c[-1]
    ma = lambda k: r(sum(c[-k:]) / k, 2) if n - p.get("ipo", 0) >= k else None
    lows = []
    for i in range(i0 + 5, n - 5):  # 前後5日でいちばん安い日＝押し目の底
        if l[i] == min(l[i - 5:i + 6]) and l[i] < last:
            lows.append((l[i], i))
    lv = []
    for v, i in sorted(lows, reverse=True):  # 今の株価に近い順。2%以内は同じ帯としてまとめる
        if all(abs(v / x["p"] - 1) > 0.02 for x in lv):
            lv.append({"p": r(v, 2), "d": i})
        if len(lv) >= 3:
            break
    return {"last": r(last, 2), "ma20": ma(20), "ma50": ma(50), "ma200": ma(200),
            "low60": r(min(l[-60:]), 2), "low52": r(min(l[i0:]), 2), "hi52": r(max(p["h"][i0:]), 2),
            "sup": [x["p"] for x in lv]}


def need_refresh(t, old, today):
    """決算データを取り直すか：初めて／8日以上前／決算発表の2日前から発表後2週間／曜日の割り当て日。"""
    if not old or not old.get("f"):
        return True
    try:
        ts = dt.date.fromisoformat(old.get("ts", "2000-01-01"))
    except ValueError:
        return True
    if (today - ts).days >= 8:
        return True
    q = old["f"].get("q") or []
    if q and (q[-1].get("gp") is None or q[-1].get("fcf") is None) and (today - ts).days >= 3:
        return True  # 直近の粗利・フリーCFが欠けている銘柄は3日ごとに取り直す
    ed = old["f"].get("ed")
    if ed and dt.date.fromisoformat(ed) <= today + dt.timedelta(days=2) and ts < today:
        return True
    # 決算発表のあと2週間は毎日取り直す（Yahoo が決算書の数字を反映するまで数日かかることがあるため）
    led = old["f"].get("led")
    if led and ts < today and (today - dt.date.fromisoformat(led)).days <= 14:
        return True
    return ts < today and zlib.crc32(t.encode()) % 5 == today.weekday() % 5


def light(f, price, cap):
    """market.json 用の軽い指標：予想PER・PSR・直近12か月の売上・売上成長率。"""
    q = [x for x in (f.get("q") or []) if x.get("rev")]
    rev = sum(x["rev"] for x in q[-4:]) if len(q) >= 4 else None
    est, pe = f.get("est") or {}, f.get("pe") or {}
    e1 = est.get("eps+1y")
    fwd = pe.get("f") or (price / e1 if e1 and e1 > 0 else None)
    a = [x for x in (f.get("a") or []) if x.get("rev")]
    if len(q) >= 8:
        g = rev / sum(x["rev"] for x in q[-8:-4]) - 1
    elif len(a) >= 2:
        g = a[-1]["rev"] / a[-2]["rev"] - 1
    else:
        g = None
    return {"fwd": r(fwd, 1), "pe": r(pe.get("t"), 1), "psr": r(cap / 1e9 / rev, 1) if rev and cap else None,
            "rev": r(rev, 2), "g": r(g, 3)}


INDICES = [("^GSPC", "S&P500"), ("^IXIC", "NASDAQ総合"), ("^DJI", "NYダウ"), ("^RUT", "ラッセル2000"),
           ("^SOX", "半導体指数（SOX）"), ("MEM", "メモリ株指数（MU・SKハイニックス・サムスン）"),
           ("^VIX", "VIX（恐怖指数）"), ("^TNX", "米10年金利"), ("CL=F", "原油（WTI）"), ("GC=F", "金"),
           ("^N225", "日経平均"), ("JPY=X", "ドル円")]
MEMORY = ["MU", "000660.KS", "005930.KS"]  # DRAMの値段は無料データに無いので、メモリ大手3社の株価の平均で代わりにする


def indices():
    """主要指数の1年分の終値と、直近1日（最後の取引時間）の5分足 → [{s, name, d, c, i}]"""
    out = []
    syms = [s for s, _ in INDICES if s != "MEM"]
    try:
        df = yf.download(syms + MEMORY, period="1y", interval="1d", auto_adjust=True, group_by="ticker", progress=False)
    except Exception:
        traceback.print_exc()
        return out
    try:
        intra = yf.download(syms + MEMORY, period="5d", interval="5m", auto_adjust=True, group_by="ticker", progress=False)
    except Exception:
        traceback.print_exc()
        intra = None

    def last_session(c):
        """5分足のうち、最後の取引時間ぶん（最後の点から20時間以内）"""
        c = c.dropna()
        if not len(c):
            return None
        c = c[c.index > c.index[-1] - pd.Timedelta(hours=20)]
        return {"m": [int(x.timestamp() // 60) for x in c.index], "c": [r(v, 3) for v in c]}

    for s, name in INDICES:
        try:
            if s == "MEM":
                parts = [df[m]["Close"].dropna() for m in MEMORY]
                parts = [p / p.iloc[0] * 100 for p in parts if len(p) > 20]
                c = pd.concat(parts, axis=1).sort_index().ffill().dropna().mean(axis=1)  # 1年前を100とした平均
            else:
                c = df[s]["Close"].dropna()
            if len(c) <= 20:
                continue
            item = {"s": s, "name": name, "d": [d.strftime("%Y-%m-%d") for d in c.index], "c": [r(v, 3) for v in c]}
            if intra is not None:
                if s != "MEM":
                    item["i"] = last_session(intra[s]["Close"])
            if s == "MEM":  # 3社それぞれの前日比（取引所が違うので1日のチャートは出さない）
                item["comp"] = []
                for m in MEMORY:
                    p = df[m]["Close"].dropna()
                    if len(p) > 1:
                        item["comp"].append({"t": m, "chg": r((p.iloc[-1] / p.iloc[-2] - 1) * 100, 2)})
            out.append(item)
        except Exception:
            print(f"指数なし {s}", file=sys.stderr)
    return out


def _news_item(n, t):
    """yfinance のニュース（新旧どちらの形式でも）→ {t, title, src, time, url}"""
    c = n.get("content") or n
    title = c.get("title")
    url = ((c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url") or c.get("link"))
    src = (c.get("provider") or {}).get("displayName") or c.get("publisher")
    tm = c.get("pubDate") or c.get("displayTime")
    if not tm and c.get("providerPublishTime"):
        tm = dt.datetime.fromtimestamp(c["providerPublishTime"], dt.timezone.utc).isoformat()
    if not title or not url or not str(url).startswith("https://"):
        return None
    summary = re.sub(r"<[^>]+>", "", str(c.get("summary") or c.get("description") or "")).strip()[:700]
    return {"t": t, "title": str(title)[:200], "src": str(src or "")[:40], "time": tm, "url": url, "sum": summary}


def stock_news(tickers):
    """銘柄ごとの最新ニュース（各5本まで）。保有株のカードに出す。時間がかかりすぎたら途中でやめる。"""
    out, start = {}, time.time()
    for t in tickers:
        if time.time() - start > NEWS_BUDGET:
            print(f"銘柄ニュースは時間切れで {len(out)} 銘柄まで", flush=True)
            break
        try:
            xs = [_news_item(n, t) for n in (yf.Ticker(ysym(t)).news or [])[:8]]
            xs = [x for x in xs if x]
            xs.sort(key=lambda x: x["time"] or "", reverse=True)
            out[t] = [{"id": hashlib.sha1(x["url"].encode()).hexdigest()[:10], **{k: x[k] for k in ("title", "src", "time", "url")}} for x in xs[:5]]
        except Exception:
            pass
        time.sleep(0.15)
    return out


def translate(texts):
    """DEEPL_KEY（GitHubのSecrets）があれば日本語に訳す。無ければ None のリスト。"""
    key = os.environ.get("DEEPL_KEY")
    if not key or not texts:
        return [None] * len(texts)
    try:
        host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
        res = requests.post(f"https://{host}/v2/translate", headers={"Authorization": f"DeepL-Auth-Key {key}"},
                            data={"text": texts, "target_lang": "JA"}, timeout=60)
        res.raise_for_status()
        return [x["text"] for x in res.json()["translations"]]
    except Exception:
        traceback.print_exc()
        return [None] * len(texts)


def news(movers):
    """市場全体（SPY・QQQ）と、値動きの大きい銘柄のニュース。新しい順に最大24本。"""
    items, seen = [], set()
    for t in ["SPY", "QQQ"] + movers:
        try:
            for n in (yf.Ticker(ysym(t)).news or [])[:6]:
                x = _news_item(n, "" if t in ("SPY", "QQQ") else t)
                if x and x["title"] not in seen:
                    seen.add(x["title"])
                    items.append(x)
        except Exception:
            print(f"ニュースなし {t}", file=sys.stderr)
        time.sleep(0.2)
    items.sort(key=lambda x: x["time"] or "", reverse=True)
    items = items[:24]
    for x, ja in zip(items, translate([x["title"] for x in items])):
        if ja:
            x["ja"] = ja
    return items


def main():
    today = dt.date.today()
    uni = build_universe()
    print(f"対象 {len(uni)} 銘柄", flush=True)
    base = site_base()
    cache = (get_json(base + "fund.json") if base else None) or {}
    print(f"前回の決算データ {len(cache)} 銘柄", flush=True)

    dates, idx, px = prices(sorted(uni), {t for t, v in uni.items() if 'w' in v['ix']})
    caps = {t: ((cache.get(t) or {}).get("f") or {}).get("cap") or 0 for t in px}
    iv_set = set(sorted(px, key=lambda t: -caps[t])[:IV_TOP]) | {t for t in px if "w" in uni[t]["ix"]}

    fund, refreshed = {}, 0
    for t in px:
        old = cache.get(t)
        if need_refresh(t, old, today):
            try:
                f = fundamentals(t)
                log_estimates(f, ((old or {}).get("f") or {}).get("elog"))
                fund[t] = {"f": f, "ts": today.isoformat()}
                refreshed += 1
            except Exception:
                traceback.print_exc()
                fund[t] = old or {"f": {}, "ts": "2000-01-01"}
            time.sleep(0.25)  # 取得先に負担をかけないよう少し待つ
        else:
            fund[t] = old
            if old and old.get("f") and not old["f"].get("etf") and "bs" not in old["f"]:
                try:  # 財務の健全性の項目がまだない銘柄は、貸借対照表だけ取りに行く
                    old["f"]["bs"] = health(yf.Ticker(ysym(t)))
                except Exception:
                    traceback.print_exc()
                time.sleep(0.25)
    print(f"決算を取り直した銘柄 {refreshed}", flush=True)
    try:  # 公式決算発表から補う数字（fund_fix.json）
        fix = json.loads((ROOT / "fund_fix.json").read_text(encoding="utf-8"))
    except Exception:
        fix = {}
    for t, items in fix.items():
        if t.startswith("_") or not (fund.get(t) or {}).get("f"):
            continue
        for x in fund[t]["f"].get("q") or []:
            for d, fx in items.items():
                if abs((pd.Timestamp(x["d"]) - pd.Timestamp(d)).days) <= 15:
                    for k in ("gp", "fcf", "eps", "rev"):
                        if x.get(k) is None and isinstance(fx.get(k), (int, float)):
                            x[k] = fx[k]
                            x.setdefault("fix", []).append(k)  # 公式発表から補った項目
    for t, v in fund.items():  # 取り直さなかった銘柄も、売上予想の記録の誤りをここで直す
        try:
            if v and v.get("f") and v["f"].get("q") and v["f"].get("elog") is not None:
                log_estimates(v["f"], v["f"]["elog"])
        except Exception:
            traceback.print_exc()

    n = len(dates)
    (OUT / "t").mkdir(parents=True, exist_ok=True)
    ntk = sorted(px, key=lambda t: -caps[t])[:NEWS_TOP]
    ntk += [t for t in px if t not in ntk and ("w" in uni[t]["ix"] or (fund[t]["f"] or {}).get("etf"))]
    reuse = None
    if os.environ.get("REUSE_STOCK_NEWS") == "1":
        # Claude の翻訳を push しただけの実行では、銘柄ニュースを取り直さない（訳した見出しとずれないように）
        try:
            old = json.loads((ROOT / "news" / "stock_raw.json").read_text(encoding="utf-8"))
            if old.get("items") and all(x.get("url") for x in old["items"]):
                reuse = {}
                for x in old["items"]:
                    reuse.setdefault(x["t"], []).append({k: x[k] for k in ("id", "title", "src", "time", "url")})
        except Exception:
            reuse = None
    snews = reuse if reuse is not None else stock_news(ntk)
    print(f"銘柄ニュース {len(snews)} 銘柄", flush=True)
    # Claude が毎日読んで見出しを日本語にするための元データ（直近4日分・重複なし。リポジトリに保存する）
    cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=4)).isoformat()
    seen_ids, sraw = set(), []
    for t, xs in snews.items():
        for x in xs:
            if x["id"] in seen_ids or not x.get("time") or str(x["time"]) < cut:
                continue
            seen_ids.add(x["id"])
            sraw.append({"id": x["id"], "t": t, "title": x["title"], "src": x["src"], "time": x["time"], "url": x["url"]})
    (ROOT / "news").mkdir(exist_ok=True)
    if reuse is None:
      (ROOT / "news" / "stock_raw.json").write_text(json.dumps(
        {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "items": sraw},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"銘柄ニュース（直近4日）{len(sraw)} 本", flush=True)
    # 日本語の事業概要がまだ無い銘柄の英語の説明（Claude が日本語の解説を書くための元データ）
    try:
        have = set(json.loads((ROOT / "site" / "data" / "profiles.json").read_text(encoding="utf-8")))
        ap = ROOT / "site" / "data" / "profiles_auto.json"
        if ap.exists():
            have |= set(json.loads(ap.read_text(encoding="utf-8")))
        praw = []
        for t in sorted(px):
            f = fund[t]["f"] or {}
            if t in have or f.get("etf") or not f.get("sum"):
                continue
            praw.append({"t": t, "name": uni[t]["name"], "sector": uni[t]["sector"] or f.get("sec") or "", "ind": f.get("ind") or "", "sum": f["sum"][:700]})
        (ROOT / "news" / "profile_raw.json").write_text(json.dumps(
            {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "items": praw},
            ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"事業概要が英語のままの銘柄 {len(praw)}", flush=True)
    except Exception as e:
        print("profile_raw 失敗", e, flush=True)
    prev = {m["t"]: m for m in ((get_json(base + "market.json") if base else None) or {}).get("stocks", [])
            if isinstance(m, dict) and m.get("iv", 0) and m["iv"] >= 5}
    ivh = (get_json(base + "ivhist.json") if base else None) or {}  # 毎日のIVの記録（IVランク用）
    ivh = {k: [x for x in v if isinstance(x, list) and len(x) == 2 and x[1] >= 5] for k, v in ivh.items() if isinstance(v, list)}
    data_day = dates[-1].strftime("%Y-%m-%d")
    market = []
    for t in sorted(px):
        p, f = px[t], fund[t]["f"]
        price = p["c"][-1]
        iv, sp = implied_vol(t, price, f.get("ed")) if t in iv_set else (None, None)
        ivd = data_day  # IVを観測した取引日
        if t in iv_set and not iv and prev.get(t, {}).get("iv"):
            iv, sp = prev[t]["iv"], prev[t].get("sp")  # 取れないときは前回の値を使う（観測日はそのまま残す）
            ivd = prev[t].get("ivd") or "不明"
        elif iv:
            h = [x for x in ivh.get(t, []) if x[0] != data_day][-259:]
            ivh[t] = h + [[data_day, iv]]
        cap = f.get("cap") or 0
        u = uni[t]
        name = u["name"] if u["name"] != t else (f.get("name") or t)
        etf = bool(f.get("etf"))
        sector = "ETF" if etf else (u["sector"] or f.get("sec") or "資本財")
        (OUT / "t" / f"{t}.json").write_text(json.dumps(
            {"t": t, "ipo": p["ipo"], **{k: p[k] for k in "ohlcv"}, "f": {k: v for k, v in f.items() if k != "elog"},
             **({"news": snews[t]} if snews.get(t) else {})},
            ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        if p["ipo"] > n - MKT_DAYS:
            # 1年分そろわない銘柄は市場一覧から外す（銘柄ページは見られる）。
            # ただしウォッチリストの銘柄は、保有の評価に使えるよう上場後の終値だけ載せる（ヒートマップ等には出さない）
            if "w" in u["ix"] and n - p["ipo"] >= 2:
                market.append({"t": t, "name": name, "sector": sector, "ix": u["ix"], "cap": cap, "young": 1,
                               "c": p["c"][p["ipo"]:][-MKT_DAYS:], "h": p["h"][p["ipo"]:][-MKT_DAYS:], "l": p["l"][p["ipo"]:][-MKT_DAYS:],
                               "v": p["v"][p["ipo"]:][-MKT_DAYS:], "ed": f.get("ed"),
                               **({"spl": p["spl"]} if p.get("spl") else {}), **({"div": p["div"]} if p.get("div") else {}),
                               **({"etf": 1} if etf else {})})
            continue
        market.append({"t": t, "name": name, "sector": sector, "ix": u["ix"], "cap": cap,
                       "c": p["c"][-MKT_DAYS:], "h": p["h"][-MKT_DAYS:], "l": p["l"][-MKT_DAYS:], "v": p["v"][-MKT_DAYS:],
                       "iv": iv, **({"ivd": ivd} if iv else {}), "ed": f.get("ed"),
                       **({"stale": dates[p["last"]].strftime("%Y-%m-%d")} if p.get("last", n - 1) < n - 1 else {}),  # 最新日の株価が取れていない
                       **({"spl": p["spl"]} if p.get("spl") else {}), **({"div": [x for x in p["div"] if x[0] >= dates[-MKT_DAYS].strftime("%Y-%m-%d")]} if p.get("div") else {}),
                       **({"ivr": ivrank(ivh.get(t))} if iv and ivrank(ivh.get(t)) is not None else {}),
                       **({"sp": sp} if sp else {}),
                       "lf": light(f, price, cap), **({"etf": 1} if etf else {})})

    if len([m for m in market if not m.get("etf")]) < 50:
        sys.exit(f"取得できた銘柄が {len(market)} 件しかないので中止します")
    big = [m for m in market if not m.get("etf") and (m["cap"] or 0) > 50e9 and len(m["c"]) > 1]
    movers = [m["t"] for m in sorted(big, key=lambda m: -abs(m["c"][-1] / m["c"][-2] - 1))[:8]]
    asof = dates[-1].strftime("%Y-%m-%d")
    old_mkt = (get_json(base + "market.json") if base else None) or {}
    old_asof = old_mkt.get("asof")
    if old_asof and asof < old_asof:
        # 古い株価では上書きしない。公開中のデータをそのまま置き直して、サイトの修正だけは反映できるようにする
        print(f"取得した株価（{asof}）が公開中のデータ（{old_asof}）より古いので、公開中のデータを使います")
        if not mirror_published(base, old_mkt):
            sys.exit("公開中のデータを読み直せなかったので中止します")
        return
    idxs = indices()
    for it in idxs:  # 指数も個別株と同じ取引日にそろえる（Yahoo の日足の反映が銘柄によってずれることがあるため）
        if it.get("d") and it["d"][-1] > asof:
            k = sum(1 for d in it["d"] if d <= asof)
            it["d"], it["c"] = it["d"][:k], it["c"][:k]
            it.pop("i", None)
            it["note"] = f"個別株のデータ（{asof}）にそろえて表示"
    data = {"asof": asof, "indices": idxs, "news": news(movers),
            "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "dates": [d.strftime("%Y-%m-%d") for d in dates], "idx": idx, "stocks": market}
    # Claude が毎朝読んで日本語にまとめるための、ニュースの元データ（リポジトリに保存する）
    (ROOT / "news").mkdir(exist_ok=True)
    (ROOT / "news" / "raw.json").write_text(json.dumps({"generated": data["generated"], "asof": data["asof"], "items": data["news"]},
                                                       ensure_ascii=False, indent=1), encoding="utf-8")
    for x in data["news"]:
        x.pop("sum", None)  # 画面用のデータには要約文を入れない（軽くするため）
    (OUT / "market.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    # Global Macro Terminal（claude.ai の別のダッシュボード）用：ETFの終値・IVだけの小さいファイルをリポジトリに保存する。
    # GMT は Claude が手動で更新するため、git で読める場所に置く（Pages の market.json は大きく、外から読みにくい）
    try:
        gmt = ["SPY", "QQQ", "IWM", "TLT", "GLD", "USO", "XLE", "FXI", "EEM", "HYG", "SLV", "UUP"]
        days = data["dates"][-MKT_DAYS:]
        etf = {m["t"]: {"c": m["c"], **({"iv": m["iv"]} if m.get("iv") else {}), **({"ivr": m["ivr"]} if m.get("ivr") is not None else {}),
                        **({"sp": m["sp"]} if m.get("sp") else {})} for m in market if m["t"] in gmt}
        # GMTのETF比較だけに使う追加の銘柄（gmt_etfs.txt）。終値だけを取り、マイ株ラボの画面（market.json）には入れない
        extra = []
        try:
            for line in (ROOT / "gmt_etfs.txt").read_text(encoding="utf-8").splitlines():
                line = line.split("#", 1)[0].strip()
                extra += [t.upper() for t in line.split() if t.upper() not in gmt and t.upper() not in extra]
        except FileNotFoundError:
            pass
        if extra:
            ix = pd.to_datetime(days)
            df = yf.download(extra, period="2y", interval="1d", auto_adjust=True, group_by="ticker", threads=True, progress=False)
            for t in extra:
                try:
                    c = df[t]["Close"].reindex(ix)
                    if c.notna().sum() < len(ix) * 0.9:  # 1割以上欠けている銘柄は入れない
                        print(f"GMT用ETF {t}: 終値が足りない（{int(c.notna().sum())}日）", file=sys.stderr)
                        continue
                    etf[t] = {"c": [r(v) for v in c.ffill().bfill()]}  # 欠けた日は前の値で埋める（prices() と同じ）
                except Exception:
                    print(f"GMT用ETF {t}: 取得できない", file=sys.stderr)
            print(f"GMT用ETF 追加 {sum(1 for t in extra if t in etf)}/{len(extra)} 銘柄", flush=True)
        gmt = gmt + extra
        (ROOT / "export").mkdir(exist_ok=True)
        (ROOT / "export" / "gmt_etf.json").write_text(json.dumps(
            {"generated": data["generated"], "asof": data["asof"], "note": "終値は配当・分割調整済み（yfinance auto_adjust）。iv はおよそ1か月先の満期のATM付近のIV（年率%）、ivr はIVランク",
             "dates": days, "missing": [t for t in gmt if t not in etf], "etf": etf},
            ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    except Exception:
        traceback.print_exc()
    # 全銘柄の下値の目安（保有銘柄に限らず全部。保有はこのファイルに入らない）
    try:
        fl = {t: floor_levels(px[t], n) for t in px if px[t]["c"][-1]}
        (OUT / "floors.json").write_text(json.dumps({"asof": asof, "items": fl}, separators=(",", ":")), encoding="utf-8")
    except Exception as e:
        print("下値の目安は作れませんでした:", e, flush=True)
    # セクター別の騰落率（グローバルマクロとも共有する小さなファイル）
    try:
        (OUT / "sectors.json").write_text(json.dumps(sector_perf(market, dates), ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:
        print("セクター別の騰落率は作れませんでした:", e, flush=True)
    print(f"IV {sum(1 for m in market if m.get('iv'))} 銘柄・スプレッドの目安 {sum(1 for m in market if m.get('sp'))} 銘柄", flush=True)
    (OUT / "ivhist.json").write_text(json.dumps(ivh, separators=(",", ":")), encoding="utf-8")
    (OUT / "fund.json").write_text(json.dumps(fund, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    old = OUT / "data.json"
    if old.exists():
        old.unlink()
    size = (OUT / "market.json").stat().st_size / 1e6
    print(f"wrote market.json ({size:.1f} MB, {len(market)} 銘柄) / 銘柄ファイル {len(px)}")


if __name__ == "__main__":
    main()
