# マイ株ラボ

S&P500・NASDAQ100（約520銘柄）＋追加した銘柄のヒートマップ・朝レポート・銘柄分析（チャート／判定／業績／割安度）を、毎朝自動で更新するページです。

- 毎朝 6:30（日本時間、火〜土）に GitHub Actions が Yahoo Finance からデータを取り、GitHub Pages に公開します。
- 見る場所：`https://<ユーザー名>.github.io/kabu-lab/`

## 最初に1回だけやること

1. リポジトリの **Settings → Pages → Build and deployment → Source** を **GitHub Actions** にする。
2. **Actions** タブ →「毎朝データ更新」→ **Run workflow** で1回手動実行（5〜15分）。
3. 終わったら上のURLを iPhone の Safari で開き、共有ボタン →「ホーム画面に追加」でアプリのように使えます。

## 中身

| ファイル | 役割 |
|---|---|
| `scripts/fetch.py` | 構成銘柄（Wikipedia）・株価（3年の日足）・決算・予想・目標株価・IVを取得して `site/data/` に書き出す |
| `site/index.html` | 画面。`data/market.json` で市場全体、`data/t/<銘柄>.json` で銘柄ごとの分析を表示 |
| `site/data/profiles.json` | 主要109社の事業概要（日本語） |
| `watchlist.txt` | 追加で見たい銘柄（1行に1つ。日本株は `7203.T`） |
| `.github/workflows/update.yml` | 毎朝の自動実行と公開 |
| `.github/workflows/add-ticker.yml` | 画面の「追加をリクエスト」（issue）から watchlist.txt に追記 |

## 銘柄の追加

画面の検索で見つからない銘柄は「追加をリクエスト」ボタンから。GitHubで issue（タイトル `add ティッカー`）が開くので、そのまま作成すると10〜30分後に追加されます。持ち主のアカウントから作った issue だけ受け付けます。

決算データは、銘柄ごとに週1回と決算発表の前後だけ取り直します（取得先に負担をかけないため）。

## 注意

- データは yfinance（Yahoo Finance の非公式な取得方法）経由です。取得に失敗する日や、数字が欠ける銘柄があります。
- 部門別の売上は無料データでは取れないため、実データでは表示されません。
- 機械的な集計で、投資助言ではありません。

## マクロ環境のカード（Global Macro Terminal との連携）

市場タブの一番上と銘柄分析に出る「マクロ環境」は `site/data/macro.json` を表示しています。
Global Macro Terminal（Claudeのアーティファクト）でデータを更新したときに、そのチャットのClaudeがこのファイルを書き換えて push します。

```json
{
 "asof": "判定した日 YYYY-MM-DD",
 "url": "Global Macro Terminal のURL",
 "lv": "red（守り）| amber（注意）| calm（平穏）",
 "stance": "今週の方針（短く）",
 "stanceWhy": "方針の理由",
 "fear": "恐怖指標のまとめ",
 "mid": "中期の底の判定",
 "long": "長期の底の判定",
 "event": "次の山場（イベント）",
 "act": "行動の目安"
}
```
3日より古いと、画面に「○日前の判定」と出ます。
