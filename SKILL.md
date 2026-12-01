---
name: agy-review
description: Get an independent second-opinion review from Google Antigravity CLI (`agy`, Gemini) — the Antigravity counterpart of `/codex:review` and `/codex:adversarial-review`. Reviews either a git diff (working tree or branch) or arbitrary files such as code, manuscripts (converted to Markdown), SKILL.md files, or notes, and returns structured findings (verdict / severity / file:line / recommendation). Review-only — never auto-fixes. Triggers: "agyでレビュー", "agyにレビューさせて", "agyにチェックさせて", "Antigravityでレビュー", "Geminiにレビュー", "agy review", "agy-review", "/agy-review", "辛口レビューをagyで". Also has a rewrite mode for Japanese manuscripts: "agyで推敲", "Geminiに日本語を直させて", "AIっぽい日本語をagyで直して", "agyでリライト".
---

# agy-review — Antigravity CLI によるセカンドオピニオン・レビュー

Claude Code の作業を、別系統のモデル（Gemini）に独立レビューさせるスキル。
OpenAI Codex プラグインの `/codex:review` / `/codex:adversarial-review` を参考に、
**git 差分だけでなく任意ファイル（原稿・スキル・メモ）にも対応**させた。

## 規約上の位置付け（2026-12 確認）

`https://antigravity.google/terms` 第6条で、**headless モードでの CLI 利用**および
**他の harness から tool / subagent として呼び出すこと**は明示的に許可されている。
禁止事項は「OAuth トークン等の認証情報を公式ランタイム外で直接使う」「agy を外部エージェントループ用の
生モデルプロキシとして流用する」こと。本スキルは未改変の `agy` CLI を正規の引数で呼ぶだけなので該当しない。
**ユーザーが依頼したときの単発タスク（subagent 呼び出し）に限って使う**。ループで自動反復させたり、
他エージェントのモデルバックエンドとして使ったりしない（禁止事項 (b) に近づくため）。

> ⚠ **データ取扱い**: 同規約第5条により、入力内容は Google の人間レビュアーが閲覧しうる。
> **未公開データ・患者情報・共著者限りの原稿・APIキー等の機密情報を含むファイルはレビューに出さない**。
> 判断に迷う場合は実行前に AskUserQuestion でユーザーに確認する。

## 基本ルール（Codex プラグインと同じ）

1. **レビュー専用**。指摘を受けても**勝手に修正しない**。結果を提示したら止まり、
   どの指摘に対応するかをユーザーに確認してからファイルに触る。
2. agy の判定・指摘の順序・file:line・確信度は**改変せずに提示**する。要約で情報を落とさない。
   Claude 側の見解（同意 / 反論）を添える場合は、agy の出力と明確に区別して後ろに書く。
3. agy が失敗した場合は、エラーの要点を報告して止まる。**Claude が代わりにレビューを捏造しない**。

## 実行方法

```bash
PY=$(command -v python3 || command -v python) || exit 1   # Python 3.9+（標準ライブラリのみ）
cd "<レビュー対象のプロジェクト>" && "$PY" ~/.claude/skills/agy-review/scripts/agy_review.py [オプション]
```

> ⚠ 重点観点は必ず `--focus "..."` で渡す。`--files` は可変長引数なので、末尾に裸の文字列を置くと
> ファイル名として飲み込まれ「ファイルが存在しない」で exit 2 になる（作成時に実際に踏んだ罠）。

### 対象の指定

| 状況 | 指定 | 動作 |
|---|---|---|
| 任意ファイル（git 不要） | `--files a.md b.py` | 行番号付き全文を渡してレビュー |
| git 管理下・未コミット変更 | 指定なし（`--scope auto`） | HEAD との差分＋未追跡ファイル |
| git 管理下・ブランチ全体 | `--scope branch [--base main]` | `<base>...HEAD` の差分 |

- git 管理外のフォルダでは `--files` が必須。
- `.docx` / `.pdf` は直接渡せない。`pandoc x.docx -t gfm -o x.md` や PDF→Markdown 変換ツールで
  Markdown 化した一時ファイル（scratchpad に置く）を `--files` に渡す。

### モード

| オプション | 用途 |
|---|---|
| `--mode standard`（既定） | 通常レビュー。バグ・論理矛盾・数値不一致など実質的な問題を指摘 |
| `--mode adversarial` | 辛口レビュー。方針・設計・前提そのものを疑い「出すべきでない理由」を探す |
| `--mode rewrite` | **原稿の推敲（日本語・英語）**。Gemini に「読みやすくして」と頼み、修正後全文を保存する（下記） |

### rewrite モード（原稿の推敲・日本語／英語）

Claude が書いた文章の癖は Claude 自身には見えにくいため、別系統の Gemini に直させる。
agy への指示は**「読みやすくして」というシンプルな一文**にとどめ、細かい文体ルールは与えない。
言語はかな・漢字の比率で自動判定する（`--lang ja|en` で明示も可）。日本語は `prompts/rewrite.md`、
英語は `prompts/rewrite_en.md`（「医学雑誌の読者にとって読みやすくして」）を使う。
ただし医学原稿で致命傷になる次の4点だけは絶対制約として課す：
**意味を変えない／数値・文献番号を一字一句残す／専門用語を変えない／主張を強めない**。
4点目は方向つき：ヘッジの削除・関連→因果・強調語の追加は禁止。**根拠に比べて誇張された表現を弱めるのは可**
（例："strongly associated" → "associated"）で、その場合は changes に必ず挙げさせる。

#### Claude 側の差分評価の基準（英語）

差分を提示するとき、各変更が改善かどうかを次の原則に照らして説明する：
1. **トピック→ストレス**：文頭（主語）に既知の情報・文脈、文末に新情報・強調。前文の新情報が次文の主語になる流れ
2. **主語と動詞を近づける**：主語は短く単純に。長い主語や挿入句で動詞が遠くならない
3. **関連する情報を近づける**（"for men and women were 1.3 and 1.1, respectively" → "1.3 among men and 1.1 among women"）
4. **動詞の名詞化を避け、動作の主体を明確に**。受動態は動作の対象を主語に置きたいときか、主体が自明なときだけ
5. **意図をもって文をつなぐ**（接続詞で重みを示す：同格は and/but、一方を主にするなら while/although）
6. **端的に**（"due to the fact that" → "because"、否定より肯定："not uncommon" → "common"）
7. **論文らしい語の強さ**：association に strong / robust を付けない等、効果量に見合った語を使う

日本語の場合も、1・2・4（文頭に何を置くか、主語と述語の距離、モノ主語の使役）は同じ観点で評価する。

```bash
"$PY" ~/.claude/skills/agy-review/scripts/agy_review.py --mode rewrite \
  --files "$SCRATCH/intro.md" --out "$SCRATCH/intro.agy-rewrite.md" [--focus "冗長な接続詞を減らす"]
```

- `--files` は1ファイルのみ。`.docx` は `pandoc 原稿.docx -t gfm -o 原稿.md` で変換してから渡す。
- 修正後全文は `--out`（省略時は `<原稿名>.agy-rewrite.<拡張子>` を原稿の隣）に保存。
- スクリプトが**機械照合**を行い、警告を出す：数値の消失・追加、文献番号の不一致、
  ヘッジ表現（可能性・示唆 / may・suggest・associated 等）の減少、因果表現（引き起こす / cause・lead to・show 等）の増加、
  強調語（顕著・明確 / strong・robust・clearly 等）の増加、分量の大幅な増減（途中切れ・情報追加の疑い）。
  強調語の**減少**は誇張を弱めた可能性があるため警告しない（changes に挙がっているかは Claude が確認する）。
- 日本語 15,000 文字、英語 40,000 文字を超える原稿は出力が途中で切れる恐れがあるため、章ごとに分割して実行する
  （英語の閾値は未検証の保守的な目安）。
- スクリプトは原文と修正文を**内容で**対応づけ、変更された文のペアを `<出力名>.pairs.md` に番号付きで書き出す
  （位置で対応づけないので、文の結合・分割があっても後続がずれない。句読点だけの変更は「句読点のみ」として独立させる。
  対応する修正文のない「削除」、原文に対応のない「追加」、類似度 0.5 未満の「変更」は警告付きで示す）。

#### 正確さの検証（Claude が必ず行う）

agy の書き換えは読みやすくなる一方で、不正確になることがある。機械照合は数値・語の増減しか見ないので、
**Gemini が書き換え、Claude が検証する**分担にする（同じ Gemini に再検証させると同じ見落としをしやすい）。

1. `.pairs.md` の**全ペア**を読む（agy の changes リストではなく、こちらを正とする。changes に挙がらない変更もある）。
2. 各ペアを次の観点で原文と照合する：
   - **主体**：誰が行った・判断したかが変わっていないか（"by the faculty" の係り先、能動化で主語が入れ替わる等）
   - **比較の対象**：何と何を比べているかが保たれているか
   - **集団・条件**：対象集団、層、時点、調整の有無などの限定が落ちていないか
   - **範囲**：all / some、「〜のみ」「〜も」などの量や範囲が変わっていないか
   - **参照先**：this / it / suggesting / 「これは」が何を指すか曖昧になっていないか（分詞構文 ", suggesting ..." は主語が曖昧になりやすい）
   - **主張の強さ**：強まっていないか。弱めた場合は、根拠に照らして妥当か
   - **文としての成立**：主語と述語が噛み合っているか、削った語で意味が欠けていないか
3. 各ペアを **採用可 / 要確認 / 採用非推奨** に分け、要確認・採用非推奨には理由を1文で添えて表にする。
   「句読点のみ」も読点の位置で係り方が変わることがあるので、読み飛ばさない。
4. 機械照合の警告と、`.pairs.md` の削除・追加・低類似度の警告は、該当ペアの判定に必ず反映する。
5. 原稿ファイルへの反映は、ユーザーが採否を決めてから行う（自動で上書きしない）。

これまでのテストで実際に見つかった劣化（いずれも機械照合は通過した）：
- **語句の削除による意味の脱落**：「重複の解消」として「喫煙が発症と関連していた」を「喫煙が関連していた」のように縮め、何と関連したのかが分からなくなった。
- **主述のねじれ**：「Xは、所見がYに似るうえに本人が自覚しにくく」のように、受動態を能動態に直した結果、主語と述語が噛み合わなくなった。
- **主体の曖昧化**："Academic performance was not evaluated by the faculty" は「教員による評価をしなかった」とも「成績評価自体をしなかった」とも読める。
- **分詞構文の尾**："which suggests that …" を "…, suggesting that …" にして、何が示唆するのかが曖昧になった。

### その他のオプション

| オプション | 既定 | 説明 |
|---|---|---|
| `--model` | `gemini-4-neon-high` | `agy models` で一覧。環境変数 `AGY_REVIEW_MODEL` でも変更可 |
| `--effort` | なし | `low`〜`max` |
| `--timeout` | 480 | agy の制限時間（秒）。スクリプト全体は +120 秒で打ち切る |
| `--max-chars` | 600000 | プロンプト上限。超過時は対象を絞る |
| `--json-out PATH` | なし | agy の生結果 JSON を保存（scratchpad 推奨） |
| `--dry-run` | — | agy を呼ばずに、送信されるファイル一覧と文字数を確認 |
| `--focus "..."` | なし | 重点観点（例: `--focus "数値の整合性を重点的に"`） |

モデルは **Gemini 系を推奨**。agy では Claude Opus / Sonnet も選べるが、Claude の作業を Claude に
レビューさせると視点の独立性が下がり、セカンドオピニオンの意味が薄れる。

### 実行時間と前景 / 背景の選択

- 実測: 数行のファイルで約30秒、3ファイル・約23,000文字の辛口レビューで約260秒。
- 小規模なら前景で実行（Bash の `timeout` を 600000 に設定）。既定 `--timeout 480` は
  480 + 猶予120 = 600秒でこの上限に収まるよう設計してある。前景で `--timeout` を増やさないこと
  （Bash が先に打ち切ると agy.exe が孤立プロセスとして残りうる）。
- 大規模・不明な場合は Bash の `run_in_background: true` で実行し、必要なら `--timeout 1200` 等に延長。
  完了通知を待つ間は他の作業を続けてよいが、結果を予想して先に書かない。
- **git 差分モードでは、実行前に `--dry-run` で送信ファイル一覧を確認する**。未追跡ファイル
  （`.gitignore` 外の新規ファイル）も自動で送信対象になるため、機密ファイルの混入を防ぐ。

## 使用例

```bash
# スキル定義ファイルを辛口レビュー
"$PY" ~/.claude/skills/agy-review/scripts/agy_review.py --mode adversarial \
  --files skills/agy-review/SKILL.md skills/agy-review/scripts/agy_review.py

# git リポジトリの未コミット変更を通常レビュー
"$PY" ~/.claude/skills/agy-review/scripts/agy_review.py

# 原稿（Markdown 化済み）を、表と本文の数値整合性を重点にレビュー
"$PY" ~/.claude/skills/agy-review/scripts/agy_review.py --files "$SCRATCH/manuscript.md" --focus "本文と表の数値の整合性"
```

## 終了コード

| code | 意味 |
|---|---|
| 0 | レビュー成功（構造化結果あり） |
| 2 | 利用側のエラー（対象なし・ファイル不在・バイナリ・上限超過・agy 未導入など） |
| 3 | agy は応答したが構造化結果が得られなかった（生応答を表示） |

## 実装上の罠（agy 1.5.13 で検証済み）

1. **`-p` は直後に値が必須**。`agy -p --mode plan "..."` と書くと `--mode` がプロンプト扱いになり exit 2。
   本スキルは `-p` を使わず stdin 入力にしているので該当しないが、手動で叩く際は `-p "プロンプト"` の順に書く。
2. **長文はコマンドライン引数で渡さない**（Windows の上限 約32KB）。
   `--input-format stream-json --output-format stream-json` で stdin に
   `{"event":"user","message":{"content":"..."}}` を1行渡す。`event` や `content` のキー名を間違えると即エラー。
3. **`--mode plan` ではツール使用が拒否される**。agy にファイルを読ませようとすると Bash が拒否され、
   1ターンで終わって構造化結果が空になる。だから内容はすべてプロンプトに埋め込み、
   プロンプト側でも「ツールを呼ぶな」と明示している。exit 3 で `denied_actions` が出たらこれを疑う。
4. 構造化結果は `result.structured_output` に入る（`response` にも JSON 文字列が入るが、こちらは使わない）。
5. Git Bash で agy の生出力を `cat` すると日本語が文字化けして見えるが、データ自体は UTF-8 で正常。
   スクリプトは stdout を UTF-8 に再設定して出力している。

## 環境

- Antigravity CLI（`agy`）: `agy --version` で確認。PATH に無い場合は環境変数 `AGY_BIN` で実行ファイルを指定。
  Windows の既定導入先は `~/AppData/Local/agy/bin/agy.exe`。
- 初回は対話モードで `agy` を起動してログインしておくこと（headless では認証フローを完了できない）。
- Python は標準ライブラリのみ使用。git 差分レビューには `git` が必要。
