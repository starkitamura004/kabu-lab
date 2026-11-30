#!/usr/bin/env python3
"""issueのタイトル（例：「add PDD, 7203.T」）から銘柄を読み取り、watchlist.txt に追記する。

GitHub Actions（add-ticker.yml）から呼ばれる。結果は GITHUB_OUTPUT に added / msg として返す。
"""
import os
import pathlib
import re
import sys

WL = pathlib.Path(__file__).resolve().parent.parent / "watchlist.txt"


def main(title):
    words = re.split(r"[\s,、，]+", title.strip())
    words = words[1:] if words and words[0].lower() == "add" else []
    cand = [w.upper() for w in words if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,11}", w)][:10]
    lines = WL.read_text(encoding="utf-8").splitlines() if WL.exists() else []
    have = {l.split("#")[0].strip().upper() for l in lines}
    added = [t for t in dict.fromkeys(cand) if t not in have]
    if added:
        with WL.open("a", encoding="utf-8") as f:
            f.write("".join(t + "\n" for t in added))
    if added:
        msg = f"追加しました：{' '.join(added)}。データの取得を始めたので、10〜30分後にページに出ます。"
    elif cand:
        msg = f"すでに登録済みでした：{' '.join(cand)}"
    else:
        msg = "銘柄を読み取れませんでした。タイトルを「add ティッカー」の形にしてください（例：add PDD）。"
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"added={' '.join(added)}\nmsg={msg}\n")
    print(msg)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
