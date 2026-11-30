# マイ株ラボ

米国株109銘柄のヒートマップ・朝レポート・銘柄分析（チャート／判定／業績／割安度）を、毎朝自動で更新するページです。

- 毎朝 6:30（日本時間、火〜土）に GitHub Actions が Yahoo Finance からデータを取り、GitHub Pages に公開します。
- 見る場所：`https://<ユーザー名>.github.io/kabu-lab/`

## 最初に1回だけやること

1. リポジトリの **Settings → Pages → Build and deployment → Source** を **GitHub Actions** にする。
2. **Actions** タブ →「毎朝データ更新」→ **Run workflow** で1回手動実行（5〜15分）。
3. 終わったら上のURLを iPhone の Safari で開き、共有ボタン →「ホーム画面に追加」でアプリのように使えます。

## 中身

| ファイル | 役割 |
|---|---|
| `scripts/fetch.py` | 株価（3年の日足）・決算・アナリスト予想・目標株価・オプションIVを取得して `site/data/data.json` を作る |
| `site/index.html` | 画面。`data/data.json` を読んで指標を計算・表示（無いときはサンプルデータで表示） |
| `.github/workflows/update.yml` | 毎朝の自動実行と公開 |

銘柄を増やす・減らすときは `scripts/fetch.py` の `UNIVERSE` を編集します。

## 注意

- データは yfinance（Yahoo Finance の非公式な取得方法）経由です。取得に失敗する日や、数字が欠ける銘柄があります。
- 部門別の売上は無料データでは取れないため、実データでは表示されません。
- 機械的な集計で、投資助言ではありません。
