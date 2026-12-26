"""Global Macro Terminal（GMT）用：CFTC の建玉明細（COT）の5年分を export/gmt_cot.json に保存する。

- 旧来の報告（Legacy・先物のみ）：投機筋（Non-commercial）の買い・売り。8市場
- 金融先物の報告（TFF・先物のみ）：レバレッジ系ファンド（Leveraged Funds）の買い・売り。金融の6市場
  （CTA だけの建玉は無料で公表されていない。レバレッジ系ファンドは CTA を含むが CTA だけではない）

取得元は CFTC の公開API（無料・登録不要）。行は [報告日, 建玉, 買い, 売り]、新しい順。
"""
import datetime as dt
import json
import pathlib
import sys
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "export" / "gmt_cot.json"
BASE = "https://publicreporting.cftc.gov/resource/"
LEGACY = "6dca-aqww"  # Legacy・先物のみ
TFF = "gpe5-46if"  # Traders in Financial Futures・先物のみ
MARKETS = {
    "13874A": "E-mini S&P500",
    "209742": "Nasdaq Mini",
    "043602": "米10年債先物",
    "098662": "ドルインデックス",
    "097741": "日本円",
    "099741": "ユーロ",
    "088691": "金",
    "067651": "WTI原油",
}
TFF_CODES = ["13874A", "209742", "043602", "098662", "097741", "099741"]  # 金・原油は TFF の対象外
YEARS = 5


def get(ds, code, cols, since):
    q = {
        "$select": ",".join(["report_date_as_yyyy_mm_dd", "open_interest_all"] + cols),
        "$where": f"cftc_contract_market_code='{code}' AND report_date_as_yyyy_mm_dd>'{since}'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": 1000,
    }
    for k in range(3):
        try:
            res = requests.get(BASE + ds + ".json", params=q, timeout=60)
            res.raise_for_status()
            out, seen = [], set()
            for x in res.json():
                d = x["report_date_as_yyyy_mm_dd"][:10]
                if d in seen:
                    continue
                seen.add(d)
                out.append([d, int(float(x.get("open_interest_all") or 0))] + [int(float(x.get(c) or 0)) for c in cols])
            return out
        except Exception as e:
            print(f"COT {ds} {code} 失敗（{k + 1}回目）: {e}", file=sys.stderr)
            time.sleep(5)
    return None


def main():
    since = (dt.date.today() - dt.timedelta(days=365 * YEARS + 7)).isoformat()
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            old = {}
    legacy, lev, failed = {}, {}, []
    for code in MARKETS:
        rows = get(LEGACY, code, ["noncomm_positions_long_all", "noncomm_positions_short_all"], since)
        if rows is None:
            failed.append(f"legacy:{code}")
            rows = old.get("legacy", {}).get(code, [])  # 取れなかった市場は前回の分を残す
        legacy[code] = rows
    for code in TFF_CODES:
        rows = get(TFF, code, ["lev_money_positions_long", "lev_money_positions_short"], since)
        if rows is None:
            failed.append(f"tff:{code}")
            rows = old.get("tff_lev", {}).get(code, [])
        lev[code] = rows
    latest = max((r[0][0] for r in legacy.values() if r), default=None)
    data = {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "latest": latest,
        "note": "CFTC COT（先物のみ）。legacy は投機筋（Non-commercial）、tff_lev はレバレッジ系ファンド（Leveraged Funds、CTAだけではない）。行は [報告日, 建玉, 買い, 売り]、新しい順",
        "names": MARKETS,
        "failed": failed,
        "legacy": legacy,
        "tff_lev": lev,
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    n = sum(len(v) for v in legacy.values())
    print(f"COT: 最新 {latest}・Legacy {n} 行・TFF {sum(len(v) for v in lev.values())} 行・失敗 {failed or 'なし'}", flush=True)


if __name__ == "__main__":
    main()
