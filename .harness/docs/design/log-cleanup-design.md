# ログ・実行状態の保持期間つき削除の設計

> **v1（実装済み）**：実装は完了している。有効化は段階的に行い、配布時の既定は `cleanup.toml` の `[cleanup].enabled` を見る。実環境で Hook が実際に起動して削除する動作は未観測である（単体テストと `--dry-run` による確認まで）。運用の手順と値は [ログ・実行状態の保持期間つき削除](../operations/log-cleanup.md) が正本である。
>
> 改版履歴：v1（2026-12-19）初版。

`.harness` 内で増え続けるログ・実行状態を、保持日数を過ぎたものから SessionStart Hook で自動削除する仕組みの設計の説明である。何を・なぜ・どう決めたかを書き、運用の手順と全設定値は運用文書に任せる。

## 1. 背景と目的

- `.harness/.harness-results/`（検査ログ・配備の退避）と `.harness/state/`（Hook と Skill の実行状態）は、利用のたびに増え、自動では消えない。放置すると容量と一覧性が劣化する。
- 目的は、対象ごとに決めた期間を過ぎた単位だけを、使用中の状態を壊さずに消すことである。経験知の本文など、消してはいけないものは設定にかかわらず守る。
- 削除前の退避やゴミ箱は持たない。消してよいと判断できる単位だけを対象にする。

## 2. クリーンアップの仕組み

### 2.1 全体の流れ

```text
SessionStart Hook（startup|resume|clear|fork、timeout 10 秒）
  → cleanup_logs.py --hook --env <claude|codex|antigravity>
  → 設定の読込みと検証（harness.py の load_cleanup_config）
  → 排他ロック（.harness-results/.cleanup-lock）を取れなければ終了
  → 間引き：last_run から 24 時間未満、または last_attempt から 1 時間未満なら終了
  → enabled = false なら last_attempt だけ記録して終了（Hook のみ）
  → 対象を cursor の位置から順に巡回（time_budget_seconds で打ち切り）
      → 単位を列挙し、単位の時刻を決める
      → 期限判定（keep_latest を除く）
      → 拒否の確認（保護パス・保護名・リンク・Git 追跡）
      → 既存ロックの取得と、取得後の再判定
      → 削除（ロックは最後）
  → マーカー（.cleanup-last-run.json）を更新
```

処理の主な関数は `cleanup_logs.py` の `execute`（間引き・マーカー・排他）、`run_targets`（巡回）、`process_target`（列挙と判定）、`_veto`（拒否の確認）、`_delete_expired`（ロックと削除）である。

### 2.2 設計判断と理由

| 判断 | 内容 | 理由 |
| --- | --- | --- |
| 設定の置き場 | 値は専用の `.harness/config/cleanup.toml` に置き、`harness.toml` には置かない | `harness.toml` はハーネスの定義であり、運用の設定値を混ぜない。導入先の変更は `cleanup.local.toml` に分ける |
| 単位の時刻 | フォルダは配下の最新のファイルの mtime、ファイルは自身の mtime、ファイル群は構成ファイルの最新の mtime。パス中の年月は使わない | 履歴は最初の送信月の下に置かれ続けるため、パスの年月では最終利用が分からない |
| 例外の単位 | `deploy-backup` だけはフォルダ自身の mtime で判定し、期限を過ぎても新しい 3 件を残す | 配備の復旧に使う退避先なので、配下の中身ではなく作成時刻で数える。復旧の最後の手段を残す |
| 単位削除 | スレッド・親 ID・セッションキーの単位でまとめて消す | 一部だけ消すと、復旧状態や履歴の整合が壊れるため |
| 既存ロックとの協調 | 削除の直前に、各実装と同じ非ブロッキングのロックを取り、取得後に期限を再判定する。取れなければ残す | 使用中の状態を壊さない。待たないので Hook が遅れない |
| 一致しないものは消さない | `pattern` と `group_regex` に一致した単位だけを対象にする | 想定外のファイルを巻き込まない |
| 拒否の優先 | 保護パス・保護名・リンク・Git 追跡は、設定にかかわらず削除しない。`git` が使えないときは、その対象を処理しない | 設定の誤りと環境の失敗の両方で、残す側に倒す（fail closed） |
| 打ち切り | 1 回の実行に時間予算（既定 4 秒、上限 8 秒）を置き、続きは次回に回す。`cursor` で前回の続きから始める | Hook の timeout（10 秒）より短くする。末尾の対象が飢えないようにする |
| Hook の挙動 | 標準出力は出さず、どんな失敗でも終了コード 0。削除またはエラーがあるときだけ標準エラーに 1 行 | セッション開始を妨げず、会話のコンテキストに何も入れない |
| 段階的な有効化 | `enabled = false` の間、Hook は削除しない。手動実行は `enabled` を無視する | 配布後に `--dry-run` で候補を確認してから有効にできるようにする |
| 設定の変更範囲 | 導入先が変えられるのは保持の値だけで、新しい対象の追加や `path`・`pattern` の変更はできない | 削除範囲の誤設定を防ぐ（4 を参照） |

### 2.3 許容している制約

- 期限の再判定から削除までの間に、ロックを使わない書込みが入る極小の時間差は残る。
- `.harness/state` などをリンクで別の場所へ移している環境では、リンクを辿らないため何も削除されない。
- Windows で他のプロセスが開いているファイルは、削除できず `skipped` に数えて次回に回す。

詳細な規則（打ち切りの扱い、安全策の全項目、手動実行の引数）は [運用仕様](../operations/log-cleanup.md) にある。

## 3. 対象ログ（出力元と残るもの）

出力元は、実際にソースを読んで確かめた箇所を書く。動作する環境は、Hook の登録（`.claude/settings.json`・`.codex/hooks.json`・`.agents/hooks.json`）と各実装の `ENVIRONMENT` などから読み取った。

### 3.1 削除の対象

| 対象名 | 出力元（スクリプト・関数） | 出力先と残るもの | 動作する環境 | 削除の単位 |
| --- | --- | --- | --- | --- |
| `harness-results`（検査ログ） | `.harness/scripts/harness.py` の `check`（`main`、`run_command`） | `.harness/.harness-results/<実行ID>/<コマンド名>.stdout.log`・`.stderr.log`。実行ID は `YYYYMMDDTHHMMSSZ-<数字6桁>` | 環境に依存しない（手動・CI で実行） | 直下のフォルダ・ファイル |
| `harness-results`（その他） | テスト（`test_compact_plus.py`・`test_claude_compact_plus.py` の一時フォルダ、`test_harness.py` のログ）、エージェントの手順書が指す作業ログ（`repository-memory` の `improvement-loop.md`） | `.harness-results/` 直下の `*-<uuid>` フォルダ、`*.log` など。個別のファイル名の出力元は未確認（作成した実行の記録がないため） | 環境に依存しない | 直下のフォルダ・ファイル |
| `deploy-backup`（配備の退避） | `.agents/skills/harness-deploy/scripts/deploy_harness.py` の `apply_plan`、`save_lock` | 配備先の `.harness/.harness-results/deploy-backup/<YYYYMMDD-HHMMSS-8桁>/` に、上書き・削除前のファイルを元のパスのまま退避 | 環境に依存しない（配備スクリプトを実行する環境） | 実行 ID のフォルダ |
| `compact-plus` | `.claude/hooks/compact_plus.py`、`.codex/hooks/compact_plus.py`（`_pre`、`_deliver` など。PreCompact・PostCompact・SessionStart・UserPromptSubmit） | `.harness/state/compact-plus/<claude または codex>/threads/<キー>/` の `checkpoint.json`・`recovery.json`・`state.md`・`backups/*.jsonl`・`.lock`。Claude は `compact-plus/claude/threads/`、Codex は `compact-plus/codex/threads/` | Claude Code・Codex。Antigravity は未登録 | スレッドのフォルダ |
| `agent-dispatch-history` | `.agents/skills/agent-dispatch/scripts/dispatch.py` と `dispatch_core/service.py`・`history.py`（`ThemeStore._save`、`save_backup`） | `.harness/state/skills/agent-dispatch/<年>/<月>/<親ID>/<codex・claude・antigravity>/<テーマ>.md` と、同フォルダの `backups/<子ID>.jsonl` | 3 環境の親から利用（依頼先ごとにフォルダが分かれる） | 親 ID のフォルダ（空の月・年も消す） |
| `agent-dispatch-requests` | スクリプトではなく、`agent-dispatch` の `SKILL.md` が親エージェントに指示する依頼文の一時ファイル | `.harness/state/skills/agent-dispatch/requests/` の依頼文。送信後に親が削除する取り残しを消す | 3 環境の親 | ファイル |
| `agent-dispatch-locks` | `dispatch_core/history.py` の `parent_lock_path`（`parent_lock`） | `.harness/state/skills/agent-dispatch/.locks/<親ID>.lock` | 3 環境の親 | ファイル（対応する履歴フォルダが無いものだけ） |
| `subagent-history` | `.claude/hooks/subagent_history.py`、`.codex/hooks/subagent_history.py`（`store`。SubagentStop） | `.harness/state/subagent-history/<claude または codex>/records/<record_id>.json`（`session_id`・`agent_id`・`agent_type`・生ログのパスなど。履歴本文は含まない） | Claude Code・Codex。Antigravity は未登録 | ファイル |
| `memory-context` | `.claude/hooks/memory_context.py`、`.codex/hooks/memory_context.py`、`.agents/hooks/memory_context.py`（`write_state`、`stop_prompt`、`reset`） | `.harness/state/memory/context/<claude・codex・antigravity>/<ハッシュ>.json`（整理案内の送出状態）、`<ハッシュ>-stop.json`（Stop の促しのカウント）、`<ハッシュ>.lock` | 3 環境 | セッションキーごとのファイル群 |

`harness-results` は、`deploy-backup` と `.cleanup-` で始まる名前（掃除自身のマーカー `.cleanup-last-run.json` と排他ロック `.cleanup-lock`。出力元は `cleanup_logs.py` の `execute`）を除いた直下を対象にする。`deploy-backup` は専用の対象が別に扱う。

### 3.2 削除しないもの

| 対象 | 理由 |
| --- | --- |
| `.harness/state/memory/long-term`・`sessions` | 経験知の本文と要約。消すと失われる正本のため、固定の保護パスにしている |
| `.harness/state/skills/repository-memory`（改善計画など） | Git で追跡する例外領域であり、固定の保護パスにしている |
| `.harness/state/skills/agent-dispatch/agents.json` | 設定ファイルであり、ログではない（保護名） |
| `.gitignore`・`README.md` | 領域の説明と無視設定。単位自身の名前が一致したら残す |
| `.cleanup-*` | 掃除自身のマーカーと排他ロック |
| Git で追跡されているファイルを含む単位 | 履歴を持つ正本を、ログとして消さない |
| リンク（symlink・junction）と、検査できない枝 | 基準の外を消さないため、走査も削除もしない |
| 使用中の単位（ロックを取れないもの） | 実行中の処理の状態を壊さない |
| リポジトリ外の CLI のログ、`uv.cache` | `.harness` の外であり、対象外 |

### 3.3 実リポジトリの現状（目安）

2026-12-19 に、このリポジトリで `ls`・`du`・`find` により読取りだけで確かめた値である。作業のたびに変わるので目安として扱う。

| 場所 | 目安 |
| --- | --- |
| `.harness/.harness-results/` | 直下 83 件、ファイル 172 個、約 1.4 MB。`deploy-backup/` はこのリポジトリには無い（配備先に作られる） |
| `.harness/state/compact-plus/` | スレッド 9 件、ファイル 19 個、約 16.8 MB（`backups/*.jsonl` が大半） |
| `.harness/state/skills/agent-dispatch/` | 親 ID のフォルダ 2 件、`requests/` は 0 件、`.locks/` は 2 件 |
| `.harness/state/subagent-history/` | 記録ファイル 188 個（`--dry-run` の単位数）、約 0.26 MB |
| `.harness/state/memory/context/` | ファイル 81 個（セッションキーの単位は 39 件）、約 0.1 MB |

## 4. 削除までの期間

### 4.1 対象ごとの値

値の正本は `.harness/config/cleanup.toml` である（導入先は `cleanup.local.toml` が上書きする）。次は配布時の既定の値で、`default_days` は 30 日である。

| 対象名 | 保持日数 | 単位の時刻 | 常に残す件数（`keep_latest`） |
| --- | --- | --- | --- |
| `harness-results` | 30（既定） | 単位の配下の最新 mtime | 新しい 5 件 |
| `deploy-backup` | 30（既定） | フォルダ自身の mtime | 新しい 3 件 |
| `compact-plus` | 30（既定） | スレッド配下の最新 mtime | なし |
| `agent-dispatch-history` | 30（既定） | 親 ID のフォルダ配下の最新 mtime | なし |
| `agent-dispatch-requests` | 1 | ファイルの mtime | なし |
| `agent-dispatch-locks` | 30（既定） | ファイルの mtime（かつ対応する履歴フォルダが無い） | なし |
| `subagent-history` | 30（既定） | ファイルの mtime | なし |
| `memory-context` | 30（既定） | 構成ファイルの最新 mtime | なし |

`agent-dispatch-requests` は、送信後に消し忘れた依頼文の取り残しを早く消すため 1 日にしている。`deploy-backup` は復旧用なので、期限を過ぎても新しい 3 件を残す。

### 4.2 期間の数え方

- 期限切れの条件は `現在時刻 - 単位の時刻 > days × 86400 秒` である。
- 未来の時刻の単位は新しいものとして扱い、削除しない。
- `keep_latest` を持つ対象は、単位を時刻の新しい順に並べ、先頭の N 件を除いて判定する。
- 単位の時刻は配下の最新の mtime なので、1 つでも新しいファイルがあれば、フォルダ全体が残る。

### 4.3 実際に削除される時期

| 条件 | 動作 |
| --- | --- |
| 実行の契機 | SessionStart のたびにスクリプトは起動するが、削除に進むのは 24 時間（`interval_hours`）に 1 回。前回の試行から 1 時間未満でも何もしない |
| 期限を過ぎた直後 | 次に間引きを通過した SessionStart で削除される。期限の日に即時には消えない |
| 時間上限 | 1 回の実行は `time_budget_seconds`（既定 4 秒）で打ち切る。残りは次回以降、前回の続きから処理する |
| `enabled = false` | Hook は削除せず、`last_attempt` だけ更新する。手動実行（`--hook` なし）は `enabled` を無視して実際に削除する |
| 対象ごとの無効化 | `[cleanup.targets.<名前>].enabled = false` でその対象だけ止まる |
| 拒否・使用中 | 保護・Git 追跡・リンク・ロック中の単位は、期限を過ぎても残る |

## 5. 期間の変更方法

### 5.1 配布元（このリポジトリ）の既定を変える

`.harness/config/cleanup.toml` を編集する。全体の既定は `[cleanup].default_days`、対象ごとは `[cleanup.targets.<名前>].days` である（`days` を省略した対象は `default_days` を使う）。

```toml
[cleanup]
default_days = 30

[cleanup.targets.agent-dispatch-requests]
days = 1
```

### 5.2 導入先で変える

導入先は任意の `.harness/config/cleanup.local.toml` に書く。`harness.local.toml` に `[cleanup]` を書くと、`cleanup.local.toml` へ誘導するエラーになる。

| 変更できるもの | 条件 |
| --- | --- |
| `default_days`・`interval_hours` | 1 以上の整数 |
| `time_budget_seconds` | 1 以上、8 以下の整数。上限は Hook の timeout（10 秒）より短くするため |
| `enabled` | 真偽値。`false` で Hook の削除を止める |
| 既存の対象の `days` | 1 以上の整数。無効化は `days` ではなく `enabled = false` を使う |
| 既存の対象の `enabled` | 真偽値 |
| 既存の対象の `keep_latest` | 1 以上の整数。0 にして残さない設定はできない |

新しい対象の追加と、`path`・`pattern`・`unit_lock` などの変更は、読込み時に拒否される。削除範囲の誤設定を防ぐためである。

```toml
[cleanup]
default_days = 14

[cleanup.targets.agent-dispatch-requests]
days = 3

[cleanup.targets.deploy-backup]
keep_latest = 5

[cleanup.targets.compact-plus]
enabled = false
```

### 5.3 反映の確認

リポジトリのルートで実行する（POSIX は `./.venv/bin/python`）。

```text
./.venv/Scripts/python.exe -X utf8 .harness/scripts/harness.py validate
./.venv/Scripts/python.exe -X utf8 .harness/scripts/cleanup_logs.py --dry-run --force
./.venv/Scripts/python.exe -X utf8 .harness/scripts/cleanup_logs.py --dry-run --force --target agent-dispatch-requests
```

- `harness.py validate` は、`cleanup.toml` と `cleanup.local.toml` の検証（型、範囲、変更できないキー）を含む。
- `--dry-run --force` は、何も削除せず、マーカーも更新せずに、削除候補を一覧する。`--target <名前>` で対象を絞る。
- 反映後は、候補と保持日数が意図どおりか確かめてから `enabled` を有効にする。

## 6. 制約と未確認

- 実環境で 3 環境の SessionStart Hook が実際に起動して削除する動作は未観測である。
- `harness-results` の直下にある個別の作業ログ（`line-ending-*.log`・`vf-*.log`・`verify-line-endings/` など）の出力元は未確認である。
- Antigravity では compact-plus と subagent-history の Hook は登録されていないため、これらの出力は無い（Hook 設定の確認による）。
