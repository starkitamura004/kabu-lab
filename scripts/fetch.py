#!/usr/bin/env python3
"""毎朝の株価・業績データを Yahoo Finance（yfinance）から取得して site/data/data.json に書き出す。

GitHub Actions から毎朝実行される。手元で試すときは:
    pip install -r requirements.txt
    python scripts/fetch.py
"""
import datetime as dt
import json
import os
import urllib.request
import math
import pathlib
import sys
import time
import traceback

import pandas as pd
import yfinance as yf

# 監視する銘柄（セクター|ティッカー 表示名,...）。増やすときはここに足すだけ。
UNIVERSE = """半導体|NVDA NVIDIA,AVGO Broadcom,TSM TSMC,AMD AMD,MU Micron,INTC Intel,QCOM Qualcomm,AMAT Applied_Materials,TXN Texas_Instruments,LRCX Lam_Research,ARM Arm,KLAC KLA,ADI Analog_Devices,MRVL Marvell
ソフトウェア|MSFT Microsoft,PLTR Palantir,ORCL Oracle,CRM Salesforce,SHOP Shopify,NOW ServiceNow,INTU Intuit,ADBE Adobe,PANW Palo_Alto,CRWD CrowdStrike,SNOW Snowflake
ハードウェア|AAPL Apple,CSCO Cisco,IBM IBM,ANET Arista,DELL Dell
通信・ネット|GOOGL Alphabet,META Meta,NFLX Netflix,TMUS T-Mobile,DIS Disney,T AT&T,VZ Verizon
一般消費|AMZN Amazon,TSLA Tesla,HD Home_Depot,MCD McDonald's,UBER Uber,BKNG Booking,TJX TJX,LOW Lowe's,NKE Nike,SBUX Starbucks
生活必需品|WMT Walmart,COST Costco,PG P&G,KO Coca-Cola,PM Philip_Morris,PEP PepsiCo,MDLZ Mondelez,CL Colgate
金融|BRK.B Berkshire,JPM JPMorgan,V Visa,MA Mastercard,BAC Bank_of_America,WFC Wells_Fargo,GS Goldman_Sachs,MS Morgan_Stanley,AXP AmEx,C Citigroup,BLK BlackRock,SCHW Schwab,SPGI S&P_Global
ヘルスケア|LLY Eli_Lilly,JNJ J&J,ABBV AbbVie,UNH UnitedHealth,MRK Merck,ABT Abbott,TMO Thermo_Fisher,ISRG Intuitive_Surgical,AMGN Amgen,PFE Pfizer,DHR Danaher,GILD Gilead,VRTX Vertex
資本財|GE GE_Aerospace,CAT Caterpillar,RTX RTX,GEV GE_Vernova,BA Boeing,ETN Eaton,HON Honeywell,UNP Union_Pacific,DE Deere,LMT Lockheed,UPS UPS
エネルギー|XOM Exxon,CVX Chevron,COP ConocoPhillips,EOG EOG
公益|NEE NextEra,CEG Constellation,SO Southern,DUK Duke,VST Vistra
素材|LIN Linde,SHW Sherwin-Williams,APD Air_Products,FCX Freeport
不動産|PLD Prologis,WELL Welltower,AMT American_Tower,EQIX Equinix"""

OUT = pathlib.Path(__file__).resolve().parent.parent / "site" / "data" / "data.json"
INDEX = "SPY"  # RSライン（市場との比較）に使う指数ETF


def universe():
    out = []
    for line in UNIVERSE.strip().splitlines():
        sector, rest = line.split("|")
        for item in rest.split(","):
            t, name = item.strip().split(" ", 1)
            out.append((t, name.replace("_", " "), sector))
    return out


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
    return t.replace(".", "-")  # BRK.B → BRK-B（Yahooの表記）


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


def prices(tickers):
    syms = [ysym(t) for t in tickers] + [INDEX]
    df = yf.download(syms, period="3y", interval="1d", auto_adjust=True,
                     group_by="ticker", threads=True, progress=False)
    idx = df[INDEX].dropna(subset=["Close"])
    dates = idx.index
    out = {}
    for t in tickers:
        try:
            d = df[ysym(t)].reindex(dates)
            valid = d["Close"].notna()
            if valid.sum() < 300:  # 指標の計算に1年以上の日足が必要
                print(f"skip {t}: データが足りない（{int(valid.sum())}日）", file=sys.stderr)
                continue
            ipo = int(valid.values.argmax())  # 上場が3年より最近の銘柄は、最初の取引日の位置
            d = d.ffill().bfill()  # 上場前は最初の値で埋める（画面側では表示しない）
            out[t] = {k: [r(v) for v in d[c]] for k, c in
                      (("o", "Open"), ("h", "High"), ("l", "Low"), ("c", "Close"))}
            vol = [r(v / 1e6, 2) for v in d["Volume"].fillna(0)]  # 百万株
            out[t]["v"] = [0 if i < ipo else v for i, v in enumerate(vol)]
            out[t]["ipo"] = ipo
        except Exception:
            traceback.print_exc()
    return dates, [r(v) for v in idx["Close"]], out


def implied_vol(tk, price):
    """約1か月先の満期で、現在値に近い行使価格のコール・プットのIV平均（年率%）。"""
    try:
        exps = tk.options
        if not exps:
            return None
        today = dt.date.today()
        exp = next((e for e in exps if (dt.date.fromisoformat(e) - today).days >= 20), exps[-1])
        ch = tk.option_chain(exp)
        vals = []
        for side in (ch.calls, ch.puts):
            near = side.iloc[(side["strike"] - price).abs().argsort()[:2]]
            vals += [float(v) for v in near["impliedVolatility"] if v and v > 0.01]
        return r(sum(vals) / len(vals) * 100, 1) if vals else None
    except Exception:
        return None


def fundamentals(t, price):
    tk = yf.Ticker(ysym(t))
    f = {}
    info = {}
    try:
        info = tk.info or {}
    except Exception:
        traceback.print_exc()
    f["cap"] = info.get("marketCap")
    f["shares"] = info.get("sharesOutstanding")
    f["pe"] = {"t": r(info.get("trailingPE")), "f": r(info.get("forwardPE"))}
    f["an"] = {
        "n": info.get("numberOfAnalystOpinions"),
        "mean": r(info.get("targetMeanPrice")), "med": r(info.get("targetMedianPrice")),
        "lo": r(info.get("targetLowPrice")), "hi": r(info.get("targetHighPrice")),
        "rt": r(info.get("recommendationMean")),
    }

    # 四半期決算（売上・粗利・EPS・フリーCF）
    q = []
    try:
        qi, qc = tk.quarterly_income_stmt, tk.quarterly_cashflow
        rev = row(qi, "Total Revenue", "Operating Revenue")
        gp = row(qi, "Gross Profit")
        eps = row(qi, "Diluted EPS", "Basic EPS")
        fcf = row(qc, "Free Cash Flow")
        if rev is not None:
            for col in sorted(rev.index):
                if pd.isna(rev[col]):
                    continue
                q.append({"d": col.strftime("%Y-%m-%d"), "rev": cell(rev, col, 1e9),
                          "gp": cell(gp, col, 1e9), "eps": cell(eps, col, 1, 2),
                          "fcf": cell(fcf, col, 1e9)})
    except Exception:
        traceback.print_exc()

    # 決算発表日と、調整後EPS（会社発表の実績）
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
            for x in q:
                qe = pd.Timestamp(x["d"])
                qe = qe.tz_localize(tz) if tz is not None else qe
                m = past[(past.index > qe) & (past.index < qe + pd.Timedelta(days=100))]
                if len(m):
                    x["rd"] = m.index[0].strftime("%Y-%m-%d")
                    if "Reported EPS" in m.columns:
                        x["adj"] = r(m["Reported EPS"].iloc[0])
                    if "EPS Estimate" in m.columns:
                        x["eest"] = r(m["EPS Estimate"].iloc[0])  # 発表前の市場予想EPS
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
                if pd.isna(rev[col]):
                    continue
                a.append({"d": col.strftime("%Y-%m-%d"), "rev": cell(rev, col, 1e9),
                          "eps": cell(eps, col, 1, 2)})
    except Exception:
        traceback.print_exc()
    f["a"] = a

    # アナリスト予想（今期・来期）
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
    return f, implied_vol(tk, price)


def previous_estimates():
    """前回公開したデータから「売上予想の記録」を読み込む（売上の予想比を出すため毎日ためていく）。"""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        return {}
    owner, name = repo.split("/", 1)
    url = f"https://{owner.lower()}.github.io/{name}/data/data.json"
    try:
        with urllib.request.urlopen(url, timeout=60) as res:
            old = json.load(res)
        return {s["t"]: s.get("f", {}).get("elog", {}) for s in old.get("stocks", [])}
    except Exception as e:
        print(f"前回データなし: {e}", file=sys.stderr)
        return {}


def month_key(d):
    return d.strftime("%Y-%m")


def log_estimates(f, elog):
    """未発表の四半期（直近決算の3か月後）の売上予想を記録し、発表済みの四半期に予想を付ける。"""
    elog = dict(elog or {})
    q = f.get("q") or []
    rev0q = (f.get("est") or {}).get("rev0q")
    if q and rev0q:
        nxt = (pd.Timestamp(q[-1]["d"]) + pd.offsets.MonthEnd(3))
        elog[month_key(nxt)] = rev0q
    for x in q:
        d = pd.Timestamp(x["d"])
        for k in (month_key(d), month_key(d + pd.offsets.MonthEnd(1)), month_key(d - pd.offsets.MonthEnd(1))):
            if k in elog:
                x["rest"] = elog[k]  # 発表前に記録した売上予想（十億ドル）
                break
    f["elog"] = dict(sorted(elog.items())[-12:])


def main():
    uni = universe()
    prev = previous_estimates()
    dates, idx, px = prices([t for t, _, _ in uni])
    stocks = []
    for t, name, sector in uni:
        if t not in px:
            continue
        last = px[t]["c"][-1]
        try:
            f, iv = fundamentals(t, last)
        except Exception:
            traceback.print_exc()
            f, iv = {}, None
        try:
            log_estimates(f, prev.get(t))
        except Exception:
            traceback.print_exc()
        stocks.append({"t": t, "name": name, "sector": sector, **px[t],
                       "iv": iv, "ed": f.pop("ed", None), "f": f})
        print(f"ok {t}", flush=True)
        time.sleep(0.3)  # 取得先に負担をかけないよう少し待つ

    if len(stocks) < 50:
        sys.exit(f"取得できた銘柄が {len(stocks)} 件しかないので中止します")
    data = {
        "asof": dates[-1].strftime("%Y-%m-%d"),
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "dates": [d.strftime("%Y-%m-%d") for d in dates],
        "idx": idx,
        "stocks": stocks,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size / 1e6:.1f} MB, {len(stocks)} 銘柄)")


if __name__ == "__main__":
    main()
