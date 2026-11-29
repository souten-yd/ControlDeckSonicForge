# Forge UI Kit

SonicForge と MediaForge が同じ見た目・同じ言葉・同じ挙動で動くための共通の土台。
正本はこのフォルダ（`ControlDeckSonicForge/frontend/kit/`）。ビルドした
`frontend/vendor/forge-kit.js`・`forge-kit.css` を各 Add-on にそのまま写して使う
（写した側では編集しない。`vendor/forge-kit.json` の版と sha256 で同じものか確かめる）。

## 入っているもの

| 層 | 中身 |
|---|---|
| トークン（`kit.css`） | `--fk-bg/surface/text/border/muted/accent`（ホストの 6 色）と派生色、`--fk-radius(-sm)`・`--fk-unit`・`--fk-control`、ライト/ダーク、density、motion |
| テーマ（`theme.ts`） | `applyTheme(theme)` がホストの ThemeTokens を全部当てる（radius_sm・spacing_unit・density・motion_reduced・safe_area を含む） |
| ホスト橋（`host.ts`） | `connectHost()`: handshake・`call()`・知らせ・`setBusy`・`syncRoute`・`notify`・`pickExportTarget`（`host.file.export`）。`HOST_METHODS` はホストの表と同じ名前 |
| 通信（`transport.ts`） | `Transport`（REST の実装 `createRestTransport`）、`ForgeError`（code・message・status）、`createEventSocket`（再接続・復帰） |
| 保存（`prefs.ts`） | `createPrefs({defaults, load, save})`。localStorage は使わない（不透明 origin で効かない） |
| 言葉（`i18n.ts`・`messages.ts`） | `registerMessages`・`t`・`useLocale`。共通の語は `fk.*` |
| 失敗（`errors.ts`） | `describeError(error)`: 符号 → 1 文。Add-on は `error.<code>` を登録 |
| 待ち（`waits.ts`） | `describeWait(wait)`: 理由（ホストの enum）・順番・見込み・使用中の相手を日本語/英語に |
| 部品（`components.tsx`） | `Shell`・`PurposeBar`・`Button`・`IconButton`・`Field`・`TextInput`・`TextArea`・`Select`・`Checkbox`・`Switch`・`Chips`・`ToggleChips`・`Tabs`・`Card`・`List`/`ListItem`・`Section`・`Facts`・`Badge`・`Notice`・`ErrorNotice`・`EmptyState`・`Progress`・`WaitNotice`・`JobCard`・`JobBadge`・`MiniProgress`・`MenuButton`・`Sheet`・`confirmDialog`・`toast`・`AssetGrid`/`AssetCard`・`SelectionBar`・`LazyAudio`・`ExpertSwitch`/`ExpertHint`/`ExpertOnly` |

## 決まり

- **普段使うものだけを見せる。** 細かい設定と実験的な機能は `ExpertOnly` の中へ。隠したものは `ExpertHint` で名前を出す。
- **要対応の印は常に出す**（`attention`）。エキスパートが切でも隠さない。
- **待ちは理由・順番・見込み・中止を出す**（`JobCard` の `state: "waiting"` と `wait`）。生の英語・enum を出さない。
- **失敗は 1 文＋出口**（`ErrorNotice` の `actions`）。
- **取り消せない操作は `confirmDialog` を挟む。**
- **メニューは押した場所に出す**（`MenuButton`）。
- 言葉: 作る / 中止 / 保存 / ダウンロード / 書き出し / 削除 / エキスパート（`messages.ts` の冒頭）。

## ビルド

`node frontend/build.mjs`（`./sf.sh ui-build`）。esbuild・react はリポジトリ直下の `node_modules`
（ControlDeck 本体の `frontend/node_modules` への symlink で足りる。取得は不要）から読む。
成果物（`vendor/forge-kit.*`・`app.js`・`app.css`）はコミットする。Add-on のサーバーは 1 枚の HTML に
インラインして返すので、初期表示は自己完結している。

## 版

`kit/index.ts` の `VERSION`。部品の props や CSS の変数名を変えたら上げ、両 Add-on の vendor を同じ版にそろえる。
