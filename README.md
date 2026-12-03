# 制度改正ウォッチ

介護保険・障害福祉サービスの改定情報を、厚労省の公開ページから集めて要約し、管理者のスマホ向けに表示します。

## 仕組み
1. 毎週月・木の朝7時に、GitHub Actions が自動で動きます。
2. 厚労省の審議会ページ(config/sources.json)で新しい回を探します。
3. 資料を読み取り、Gemini で要約します。結果は data/items.json に追加されます(「自動作成・未確認」の印付き)。
4. 画面を作り、パスワードを掛けて GitHub Pages に公開します。

## 必要な設定(最初の1回)
- Secrets に GEMINI_API_KEY(Google AI Studio のキー)と PAGE_PASSWORD(管理者に共有するパスワード)を登録する。
- Settings → Pages の Source を「GitHub Actions」にする。
- 任意: Variables に GEMINI_MODEL を登録するとモデルを変えられる(未設定なら gemini-flash-latest)。

## 守ること
- APIキーとパスワードは、コードやチャットに書かない。必ず Secrets に入れる。
- 事業所名・利用者・社内の数字は、このリポジトリに入れない。
- 画面の要約は非公式です。必ず原文で確認する。

## 内容を直したいとき
data/items.json を編集します。確認済みの項目は "auto": false にすると、「自動作成・未確認」の印が消えます。
「次の節目」の欄は index.template.html の中にあり、手動で更新します。
