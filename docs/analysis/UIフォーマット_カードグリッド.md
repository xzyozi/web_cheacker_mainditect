---
title: "UIフォーマット: Civitai風カードグリッド"
document_type: "analysis_note"
document_role: "reference"
ssot_scope: "ui_card_grid_format"
status: "draft"
version: "1.0"
created_at: "2026-12-02"
updated_at: "2026-12-02"
author: "xzyozi"
owner: "xzyozi"
purpose: "Civitaiのフロント実装を解析した結果を一覧画面のUIフォーマットとして固定し、同種の一覧画面へ最小作業で適用するため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../README.md）"
  - "用語集（相対パス: ../../CONTEXT.md）"
---
# UIフォーマット: Civitai風カードグリッド

一覧画面を「画像主体のカードを最大4列で並べ、クリックで詳細を出す」形式にするためのフォーマット。Civitai（https://civitai.com/models）の公開ソース（GitHub `civitai/civitai` の `main` ブランチ）を解析し、運用コンソールに必要な要素だけを取り出した。

実装は `web/packages/ops-ui-kit/src/components/CardGridView.tsx` と `styles.css` の `ops-cg-*` クラスで提供する。画面側はデータ項目をカードの枠へ割り当てるだけでよい。

## 1. 解析元と取り出した要素

| 解析元ファイル（civitai/civitai） | Civitaiの実装 | 本フォーマットでの扱い |
| :-- | :-- | :-- |
| `src/components/MasonryColumns/MasonryProvider.tsx` | 列幅320px、最大7列、間隔16px。画面幅から列数を計算する | 最大列数（既定4）と最小カード幅（既定220px）をCSS変数で渡し、列数はCSSだけで自動調整する。間隔16px |
| `src/components/MasonryColumns/MasonryGrid.tsx` | `display: grid` と `repeat(列数, 列幅)` | `repeat(auto-fill, minmax(...))` で同じ挙動をJS計算なしで実現する |
| `src/components/Cards/FeedCard.tsx` | 縦横比 portrait `7/9`、landscape `9/7`、square `1` | 既定は portrait `7 / 9`。`aspectRatio` で変更できる |
| `src/components/Cards/Cards.module.css` | 画像は `object-fit: cover` と `object-position: top center`。ホバーで画像を1.05倍。下部に `linear-gradient(transparent, rgba(0,0,0,.6))`。チップは `rgba(0,0,0,.31)` 背景の白太字。タイトルは `text-shadow` 付き | 同じ構成を採用した。拡大の時間は400msから240msへ短縮し、`prefers-reduced-motion` では止める。チップ背景は文字の読みやすさを優先して `.45` にした |
| `src/components/Cards/ModelCard.tsx` | 上段に種別などのチップ、下段にタイトル（3行で省略）と作者、最下段に統計 | 上段 `chips`、下段 `title`（3行）、`subtitle`（2行）、`footer`（1行）の4枠にした |
| `src/components/Model/Infinite/ModelFiltersDropdown.tsx` | フィルタはボタンから開くポップオーバー（モバイルはドロワー）。適用中の件数をバッジで示す | 検索パネルを開閉式にした。閉じても件数と絞り込み中の語、解除ボタンは残す |

Civitaiの詳細はページ遷移で開くが、運用コンソールでは一覧の文脈を保つため右側ドロワーで開く。広告枠、装飾フレーム、リアクション、仮想スクロールは取り込まない。

## 2. 画面構成

1. 検索パネル（開閉式）
   - 常に表示: 開閉ボタン、`表示件数 / 全件数`。
   - 閉じている間: 絞り込み中の語と解除ボタンを表示する。
   - 開いている間: 検索欄と `panelExtra`（追加フォームなど）を表示する。
   - `collapseStorageKey` を指定すると開閉状態を `localStorage` に保存する。
2. カードグリッド
   - 最大 `columns` 列（既定4）。セル幅が `minCardWidth` 未満になる幅では列数が自動で減る。
   - 0件のときは `emptyMessage` を表示する。
3. 詳細ドロワー
   - カードのクリックまたはキーボード操作で開く。幅は最大520px、モバイルでは全幅。
   - Esc、閉じるボタン、背景クリックで閉じ、フォーカスを元のカードへ戻す。
   - 上に別のモーダル（画像拡大など）が重なっている間は、Escで詳細を閉じない。
   - 一覧の再取得で対象の項目が消えた場合（削除後など）は自動で閉じる。

## 3. カード構成

| 枠 | 位置 | 表示ルール | 渡す値の例 |
| :-- | :-- | :-- | :-- |
| `media` | カード全面 | 画像を上端基準で切り抜く。未指定ならタイトル頭文字のプレースホルダ | スクリーンショット、サムネイル |
| `chips` | 左上 | 半透明の黒背景に白太字。意味のある分類値だけを渡す | ページ種別、状態 |
| `title` | 下部 | 太字16px、最大3行 | ホスト名、名称 |
| `subtitle` | 下部 | 13px、最大2行 | 完全なURL、説明 |
| `footer` | 下部最下段 | 13px、1行、数字は等幅 | 更新日時、件数 |
| `ariaLabel` | なし | カードボタンのアクセシブル名 | `<URL> の詳細を開く` |

一覧カードには操作ボタンを置かない。削除などの操作は詳細ドロワーに置く。カード自体を1つのボタンにするため、内部にリンクやボタンを入れると入れ子の操作要素になる。

## 4. 別の一覧画面へ適用する手順

既存の `DataListView`（表形式）から切り替える場合の作業は次の3つだけである。

1. `columns` 配列の代わりに、1件をカードの枠へ割り当てる `getCard` を書く。表の「主列」を `title` と `subtitle`、「分類列」を `chips`、「日時列」を `footer`、「画像列」を `media` にする。
2. 表の残りの列と操作ボタンを `renderDetail` へ移す。項目一覧は `ops-cg-detail-list`（`dl`）で縦に並べる。
3. 一覧の上にあった追加フォームは `panelExtra` へ移す。開閉状態を保持したい画面は `collapseStorageKey` に画面固有のキーを渡す。

`getKey`、`getSearchText`、`searchPlaceholder`、`emptyMessage` は `DataListView` と同じ意味なので、そのまま流用できる。

## 5. 他サイトのUIを取り込むときの進め方

1. 対象サイトのソースが公開されているか確認する。公開されていれば、描画後のHTMLではなくリポジトリのカード、グリッド、フィルタの部品を読む。SPAは `web_fetch` でHTMLを取得しても中身がほとんど得られない。
2. 数値（列幅、間隔、縦横比、グラデーション、影、時間）とレイアウト規則だけを表に書き出す。コードは写さず、既存のデザイントークン（`--ops-*`）へ置き換える。
3. 画面固有の処理を持たない汎用部品として UIキット側に1つ作り、画面側はデータの割り当てだけを書く。
4. 本書の第1章と同じ形式で「解析元 → 取り込んだ値 → 変更点と理由」を記録する。

## 6. 改訂履歴

| 版 | 日付 | 内容 |
| :-- | :-- | :-- |
| 1.0 | 2026-12-02 | 初版。Civitaiのカード、グリッド、フィルタ実装を解析し、`CardGridView` として実装 |
