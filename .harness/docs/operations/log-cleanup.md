# ログ・実行状態の保持期間つき削除

`.harness` 内で増え続けるログ・実行状態を、対象ごとの保持日数を過ぎたものから SessionStart Hook で自動削除します。実装は [`cleanup_logs.py`](../../scripts/cleanup_logs.py)、設定の正本は専用ファイル [`cleanup.toml`](../../config/cleanup.toml)（`harness.toml` はハーネスの定義だけで、削除の設定値を持ちません）です。この文書が仕様の正本で、他の文書はここへリンクします。

経験知の本文（`.harness/state/memory/long-term/`・`sessions/`）、索引・要約などの生成物、`.harness/state/skills/repository-memory/`、リポジトリ外の CLI のログ、`uv.cache` は対象外です。削除前の退避やゴミ箱はありません。

## 対象

`days` を省略した対象は `default_days`（30）を使います。

| 対象名 | 場所（`.harness/` からの相対） | 削除の単位 | 保持日数 | 補足 |
| --- | --- | --- | --- | --- |
| `harness-results` | `.harness-results/` 直下 | ファイル・フォルダ | 既定 | `deploy-backup` と `.cleanup-` で始まる名前は除く。新しい5件は期限を過ぎても残す |
| `deploy-backup` | `.harness-results/deploy-backup/` の実行IDフォルダ | フォルダ | 既定 | 新しい3件は期限を過ぎても残す。フォルダ自身の更新時刻で判定する |
| `compact-plus` | `state/compact-plus/<環境>/threads/<キー>/` | スレッドのフォルダ（配下を一括） | 既定 | 使用中のスレッドは残す |
| `agent-dispatch-history` | `state/skills/agent-dispatch/<年>/<月>/<親ID>/` | 親IDのフォルダ（配下を一括） | 既定 | 空になった月・年フォルダも削除する。使用中の親は残す |
| `agent-dispatch-requests` | `state/skills/agent-dispatch/requests/` | ファイル | 1 | 送信後に消し忘れた依頼文の取り残し用 |
| `agent-dispatch-locks` | `state/skills/agent-dispatch/.locks/*.lock` | ファイル | 既定 | 対応する履歴フォルダが無いロックだけ削除する |
| `subagent-history` | `state/subagent-history/<環境>/records/*.json` | ファイル | 既定 | 履歴本文は含まない記録だけ |
| `memory-context` | `state/memory/context/<環境>/` | セッションキーごとのファイル群 | 既定 | `<キー>.json`・`<キー>-stop.json`・`<キー>.lock` を1つにまとめて判定する |

`deploy-backup` は配備の復旧に使う退避先なので、期限を過ぎても新しい3件を残します。

## 判定と削除の規則

- **単位の時刻**：フォルダは配下のすべてのファイルの最新の更新時刻、ファイルはそのファイルの更新時刻、ファイル群は構成ファイルの最新の更新時刻です。パス中の年月は使いません（`agent-dispatch` の履歴は最初の送信月の下に置かれ続けるため）。`deploy-backup` だけはフォルダ自身の更新時刻を使います。
- **期限**：`現在時刻 - 単位の時刻 > days × 86400 秒` のとき期限切れです。未来の時刻は新しいものとして扱います。`keep_latest` を持つ対象は、時刻の新しい順に N 件を除いて判定します。
- **一致しないものは消さない**：`pattern`（基準パスからの相対パス。`/` 区切りの各要素に `fnmatch` を使い、`**` は使わない）に一致した単位だけを削除します。`memory-context` は `group_regex` に一致しないファイルを削除しません。
- **削除できなかった分**：読取り専用は1回だけ書込み可能にして再試行します。Windows で開かれているファイルなど削除できないものは `skipped` に数え、残りを次回以降に削除します。
- **打ち切り**：1回の実行は `time_budget_seconds`（既定4秒、上限8秒。Hook の `timeout` 10秒より短くするため、`cleanup.toml` と `cleanup.local.toml` の検証で超過を拒否します）で打ち切ります。単位の列挙・走査・孤立ロックの探索の途中でも予算を確認し、中断した単位は削除しません。単位の削除を始めたら完了まで続け、新しい単位を始める前に確認します。`git ls-files` は5秒でタイムアウトし、`git` を使えないときと同じく、その対象を処理しません。続きは次回に、前回の最後の対象の次から処理します。

## 安全策

設定の内容にかかわらず、次は削除しません。

- 保護パスの配下・上位の単位：`.harness/state/memory/long-term`、`.harness/state/memory/sessions`、`.harness/state/skills/repository-memory`。
- 単位自身の名前が `agents.json`・`.gitignore`・`README.md`・`.cleanup-*` のもの（Windows は大文字小文字を区別しません）。単位の配下にこれらの名前のファイルがあっても、それだけでは単位を残しません（`deploy-backup` の退避に `README.md` や `.gitignore` が含まれるため）。
- Git で追跡されているファイルを含む単位（非 UTF-8 のファイル名も照合します）。追跡の確認に `git` が使えないとき（Git 管理外のフォルダを含む）は、その対象を処理せず、削除しません。
- symlink・junction などのリンク。基準パス、パターン展開の途中の階層、単位、単位の配下のどれがリンクでも、その枝を走査も削除もしません。調べられない枝も同様です。`.harness/state` などをリンクで別の場所へ移している環境では、掃除は何も削除しません。手動実行（`--hook` なし）では、スキップした枝のパスと理由を標準出力に出します。

使用中の状態を壊さないため、削除の直前に既存のロックと協調します。

| 対象 | ロック | 規則 |
| --- | --- | --- |
| `compact-plus` | スレッドの `.lock` | 取得できなければスレッド全体を残す。取得後に期限を再判定し、期限内なら削除しない |
| `agent-dispatch-history` | `.locks/<親ID>.lock` | 同上 |
| `memory-context` | `<キー>.lock` | 同上。ロックファイルが無いグループはロックなしで判定する |
| `agent-dispatch-locks` | 孤立ロック自身 | 対応する `<年>/<月>/<親ID>/` が無く、非ブロッキングで取得できたときだけ削除する。取得後にも対応フォルダの有無を再確認し、現れていれば削除しない |

ロックの取り方は各実装と同じです（Windows は `msvcrt` の非ブロッキング、POSIX は `fcntl.flock` の非ブロッキング）。単位の中の `.lock` は、ほかのファイルを削除した後、最後に削除します。

`compact-plus` はスレッド単位で一括削除するため、`days` を超えて圧縮のない会話の復旧状態は失われます。次の圧縮で要約が最初から作られ、経験知の本文は消えません。`memory-context` を削除すると、その会話の整理案内の送出状態と Stop のカウントが初期化されます。

### 制約として許容している点

次は設計上の制約として許容し、対策を入れていません。

- 期限と使用中の再判定からファイルを削除するまでの間に、ロックを使わない書込みが入る極小の時間差（TOCTOU）は残ります。
- `.harness-results` 自体がリンクのとき、マーカーと排他ロックはリンク先に作られます（`[cleanup]` の対象はリンクとして走査しないため削除は起きません）。
- `keep_latest = 0` は設定の検証で拒否されます（`keep_latest` は正の整数）。残さない設定にはできません。
- ファイル群（`memory-context`）の削除は、画面のメッセージと件数をグループ単位で表示します（構成ファイルごとではありません）。

## 実行の制御

| 項目 | 内容 |
| --- | --- |
| 実行間隔 | `interval_hours`（24）に1回。前回の全対象の完了（`last_run`）から未満、または前回の試行（`last_attempt`）から1時間未満なら何もしません |
| マーカー | `.harness/.harness-results/.cleanup-last-run.json`。`last_run`・`last_attempt`（UTC）、`last_env`（最後に起動した環境名）、`cursor`（次に処理する対象の番号）。時間切れの打ち切りでは `last_run` を更新しません |
| 排他 | `.harness/.harness-results/.cleanup-lock` の非ブロッキングロックを取得できなければ、何もせず終了します |
| 有効化 | `[cleanup].enabled` が `false` の間は、`--hook` の削除だけを止めます（マーカーの `last_attempt`・`last_env` は更新する）。手動実行は `enabled` を無視します。既定の config では段階的な有効化のため、`enabled` の値を確認してください |
| 対象ごとの無効化 | `[cleanup.targets.<名前>].enabled = false` で、その対象だけを止めます |

## 手動実行

リポジトリのルートで実行します（POSIX は `./.venv/bin/python`）。

```text
./.venv/Scripts/python.exe -X utf8 .harness/scripts/cleanup_logs.py --dry-run --force
./.venv/Scripts/python.exe -X utf8 .harness/scripts/cleanup_logs.py --target agent-dispatch-requests
```

| 引数 | 動作 |
| --- | --- |
| `--dry-run` | 削除候補を標準出力に一覧する。何も削除せず、マーカーも `.cleanup-lock` も作らない。実行間隔は無視する |
| `--force` | 実行間隔を無視する |
| `--target <名前>` | 指定した対象だけを処理する（複数指定できる）。マーカーは更新しない |
| `--root <パス>` | 基準のリポジトリを変える（テスト用） |
| `--hook` | Hook 用。標準出力を出さず、引数・`--root`・設定の不正、例外、`SystemExit`、`KeyboardInterrupt` のどれでも終了コード 0（標準エラーは文字化けしない形で出力する）。削除またはエラーがあったときだけ標準エラーに `cleanup: deleted N, skipped M` を出す |
| `--env <claude\|codex\|antigravity>` | マーカーの `last_env` に記録する環境名。`--env` なしの手動実行は `manual` を記録する |

`--hook` なしの手動実行は、設定不正で終了コード 1 を返します。`--dry-run` なしの手動実行は、`enabled` にかかわらず実際に削除します。

## 設定

[`cleanup.toml`](../../config/cleanup.toml) の `[cleanup]` の値は `default_days`、`interval_hours`、`time_budget_seconds`、`enabled` と、対象ごとの `[cleanup.targets.<名前>]` です。対象の `path` は基準パス、`pattern` は単位を選ぶ相対パターンで、どちらも相対パスで `..` を含められません。ほかのキー（`exclude`、`time_basis`、`group_regex`、`unit_lock`、`orphan_unless_exists`、`prune_empty_parents`）は対象の単位とロックを決めるため、配備元の設定の値を使います。`keep_latest` は新しい N 件を期限にかかわらず残す件数です。

導入先は任意の `.harness/config/cleanup.local.toml` で、保持の値だけを変更できます。`harness.local.toml` には書けません（`[cleanup]` を書くとエラーになり、`cleanup.local.toml` へ誘導されます）。読込みと検証は `harness.py` の `load_cleanup_config` が行い、`harness.py validate` が検査します。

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

変更できるのは `default_days`・`interval_hours`・`time_budget_seconds`・`enabled`、既存の対象の `days`・`enabled`・`keep_latest` だけです。新しい対象の追加と、`path`・`pattern`・`unit_lock` などの変更は読込み時に拒否されます（削除範囲の誤設定を防ぐため）。`days` は正の整数で、無効にするときは `enabled = false` を使います。

## Hook の登録

3環境とも SessionStart の matcher `startup|resume|clear|fork`、timeout 10 で、venv-notice の前に `cleanup_logs.py --hook --env <環境名>` を登録します。実行間隔の制御はマーカーで行うため、起動のたびにスクリプトは起動しますが、削除は24時間に1回です。

| 環境 | 設定ファイル | 補足 |
| --- | --- | --- |
| Claude Code | [`.claude/settings.json`](../../../.claude/settings.json) | `"shell": "bash"`。`--env claude` |
| Codex | [`.codex/hooks.json`](../../../.codex/hooks.json) | `command` と `commandWindows`。`--env codex`。変更後は `/hooks` で信頼の再承認が必要になる場合がある |
| Antigravity | [`.agents/hooks.json`](../../../.agents/hooks.json) | グループ名 `log-cleanup`（`venv-notice` の前）。`uv run --no-cache --project ..` で起動し、`--env antigravity`。事前に同期済みの仮想環境とオフラインキャッシュが必要 |

Hook は標準出力を出さないため、会話のコンテキストには何も入りません。

## 関連する文書

- [compact-plus の設計と運用](compact-plus.md)：スレッドの構成とロック。
- [サブエージェント履歴の参照](subagent-history.md)：履歴メタデータの記録。
- [agent-dispatch](../../../.agents/skills/agent-dispatch/SKILL.md)：履歴・依頼文・親ロックの構成。
- 記憶 Hook の実行状態（`.harness/state/memory/context/README.md`）：`memory-context` の状態ファイル。
