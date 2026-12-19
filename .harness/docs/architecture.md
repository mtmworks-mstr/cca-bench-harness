# 構成

`AGENTS.md` は短い案内図で、Codex と Antigravity が読み、Claude Code は `CLAUDE.md` から import します。Antigravity は固有の補足を `GEMINI.md` に置きます。タスクに合う Skill が具体的な手順を示し、`.harness/docs/` は現在の構成・規約、`.harness/state/memory/` はセッション単位の学習と選択された共有経験知を扱います。

```text
依頼 → AGENTS.md（Claude Code は CLAUDE.md、Antigravity は GEMINI.md も併用） → 該当 Skill → 必要な .harness/docs / .harness/state/memory
                              ↓
              対応する役割のサブエージェントを起動
                              ↓
                     検索・変更・検査
                              ↓
                      親が結果を統合
```

## 共通の構成

Skill 名は `delegate-<役割>`、役割名は `investigate`、`implement`、`review`、`verify` です。役割の責務・範囲・報告・完了条件は共通の `.agents/skills/delegate-<役割>/SKILL.md` が定めます。役割の起動手順は実行環境ごとに `references/launch-codex.md`・`references/launch-claude.md`・`references/launch-antigravity.md` に分け、SKILL.md は現在の環境に対応する手順だけを読むよう案内します。環境固有の記述（起動方法、`agent.toml` など）は共通ファイルに置きません。`harness.py` が共通ファイルへの混入を検査します。

調査・実装・レビュー・検証は各 Skill の基準に従い、親が起動ツールで対応する役割を指定し、担当範囲を渡して完了を待ちます。各 Skill が小さい・小規模と定める作業（調査は外部アクセスを伴わず、コストに見合う範囲の調査（コストは、起動と報告の読込みの費用と、親が読んだ内容が後の呼出しで読み直される累積の費用で比べ、まとめたコマンドも1件ずつ合算する。目安は、特定済みの数ファイル・合計数百行程度）、実装は親が内容を読み終え、受入条件が自明な、数か所の編集で済む修正、レビューは親が全文を読み自分では書いていない1ファイル・数行の差分）は親が直接行ってよいものとし、検証の起動条件と例外は `delegate-verify` に従います。複数役割はそれぞれ起動し、親が結果を統合します。同じファイルの同時編集は割り当てません。これら以外では、ユーザーが親の直接処理を明示した場合、または起動ツール・該当役割が使えない場合に親が処理し、後者では理由を報告します。別名のエージェントを該当役割の起動成功として扱いません。Skill を読むだけでは起動せず、定義ファイルの読み込みを確認できない場合は断定しません。

## Codex 固有

`.codex/config.toml` は共通のサブエージェント設定です。役割定義は `.codex/agents/<役割>.toml` に置き、個別登録なしで検出します。Codex は信頼済みプロジェクトの設定を読み込みます。役割の `sandbox_mode` は親セッションの実行時権限を上書きしません。起動は `codex -C <repo>` で導入先ルートを session cwd に固定します。

## Claude Code 固有

`CLAUDE.md` が `AGENTS.md` を import します。役割定義は `.claude/agents/<役割>.md`（モデル、`effort`、`disallowedTools`。現在のモデルと `effort` は仮設定）に置き、本文は共通 SKILL.md を読む指示だけです。Claude Code は `.agents/skills/` を Skill として探索しないため、`.claude/skills/<名前>/SKILL.md` に薄いラッパーを置きます（ハーネスの対象は `.harness/config/harness.toml` が定める4役割の Skill、`repository-memory`、`agent-dispatch`）。ラッパーは正本と一致する `name` と `description`、正本への相対リンク、Read 指示だけを持ち、手順は書きません。symlink は Windows の Git が実体化できない場合があるため使いません。`harness.py` は登録対象の `name`・`description` の一致、正本の存在、リンク、本文の短さを検査します。`.claude/settings.json` は権限設定で、初期有効は `.env` 系の読み取り禁止です。サブエージェントは親の会話履歴を引き継がず、渡した指示文だけが入力になります。親の permission mode が `bypassPermissions`、`acceptEdits`、`auto` のときは役割側の `permissionMode` は無視されます。

## Antigravity 固有

`AGENTS.md` の自動読込に加えて、`GEMINI.md` が Antigravity 固有の補足を担います。役割定義は `.agents/agents/<役割>.md`（`subagent: true`、`mainAgent: false`、仮設定の `model: flash`、`tools` 制限）に置き、本文は共通 `SKILL.md` を読む指示と制約を置きます。Antigravity は `.agents/skills/` を直接探索するためラッパーは不要です。サブエージェントは親の会話履歴を引き継がず、起動時の指示文だけが入力になります。

`.agents/hooks.json` は `PreToolUse`（`.agents/hooks/pretool_guard.py` と `guard_rules.json`）および `SessionStart`・`PreInvocation`・`Stop`（`.agents/hooks/memory_context.py`）を登録します。各 Hook は作業ディレクトリが `.agents/` に固定され、`uv run --no-cache --project ..` で起動します。この4件は直接起動への移行を保留した例外です。`.agents/plugins/` には Antigravity 用 MCP プラグイン（`fetch`：`uvx mcp-server-fetch`）を置き、`investigate` が `call_mcp_tool` で外部一次資料の原文を取得します。

Antigravity の `PreToolUse` 入力には `agent_type` 相当の識別情報がないため、Hook 側で役割別のコマンド制限は行いません。役割制限は `.agents/agents/*.md` の `tools` 許可リスト（全役割から `invoke_subagent` を除外し、`investigate` と `review` は `edit_file`・`write_file` も除外。MCP ツールは既定の MCP 継承で自動付与されるため `tools` には記載しない）を第一の防壁とし、共通の `.env` 系・機密パス保護と `guard_rules.json` による `run_command` 先頭トークン規則を `.agents/hooks/pretool_guard.py` が担います。`subagent-history`（`SubagentStop`）・`compact-plus`（`PreCompact` / `PostCompact`）・`SubagentStart` は非対応であり、履歴確認は `invoke_subagent` が返す `conversationId` と `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略行のみ `transcript_full.jsonl`）の直接参照、子への記憶注入は親が `.harness/state/memory/index.md` から選んで渡す運用、圧縮対策は段階区切りのセッション分割・手動 `/compact`・計画書や Artifact への外出しで補います。

`agent-dispatch` は Codex・Claude Code・Antigravity の 3 環境双方向に対応しており、Antigravity 親からの起動は `run_command` で `BypassSandbox: true` を指定し、Antigravity を子として起動する場合は既定が読取り専用で、`--allow-edit` 指定時のみワークスペース編集を許可します（`--edit-path` 非対応、`command(*)` は拒否）。

## 共通の設定と検査

`.harness/config/harness.toml` が検索と検査の設定の正本です。`.harness/scripts/inspect_repo.py` はファイル候補と指定範囲を別々に表示します。`.harness/scripts/harness.py` は設定と資料の構造を検査し、設定されたコマンドを実行して短い結果を返します。構造検査は共通部分と環境別の部分に分かれ、`--env` で対象の環境を選べます（省略時は全環境）。生出力は `.harness/.harness-results/` に保存し、Git には含めません。

`.harness/state/memory/` は Git 共有の中期記憶と、採用した長期経験知を扱います。短期記憶はセッション内の作業継続に使い、compact の要約は中期保存の証拠ではありません。索引 `index.md`・`MEMORY.md` などは追跡しない生成物で、`harness.py memory build` と Hook が作ります。詳細は [保存方針](operations/repository-knowledge.md) を参照します。`.harness/state/subagent-history/codex/records/`（Codex）と `.harness/state/subagent-history/claude/records/`（Claude Code）は Git 管理外の履歴メタデータであり、各環境の履歴 Hook が記録します（Antigravity は履歴 Hook を持たないため記録しません）。

3環境とも `SessionStart`（matcher `startup|resume|clear|fork`）に `.harness/scripts/cleanup_logs.py --hook --env <環境名>` を登録し（`.claude/settings.json`、`.codex/hooks.json`、`.agents/hooks.json` のグループ `log-cleanup`）、`.harness` 内のログ・実行状態を保持日数を過ぎたものから24時間に1回削除します。標準出力は出さず、対象・安全策・設定は [ログ・実行状態の保持期間つき削除](operations/log-cleanup.md) に従います。

Codex では、`.codex/hooks.json` は[履歴 Hook](operations/subagent-history.md) と [compact-plus Hook](operations/compact-plus.md) を登録します。後者は `PreCompact` の transcript バックアップと要約、`PostCompact` の状態更新、`SessionStart` と `UserPromptSubmit` の復旧を担当します。要約の正本は `.harness/state/compact-plus/codex/threads/<thread-key>/checkpoint.json`、生の退避物は同じスレッドの `backups/` に置き、いずれも Git 管理外です。[設計書](operations/compact-plus.md) にスレッド識別と障害時の扱いを記します。

Codex の `PreToolUse` は `.codex/hooks/pretool_guard.py` を呼び、`.codex/hooks/guard_rules.json` の `rules` にある `forbidden` のコマンド接頭辞を拒否します。初期値は空で、追加の判定はありません。`prompt` の扱いと Codex CLI による実配送は未確認です。パターンはセキュリティ境界ではありません。

Claude Code では、`.claude/settings.json` の `hooks` が `SubagentStop`（matcher `*`）と `UserPromptSubmit` に [履歴 Hook](operations/subagent-history.md)（`.claude/hooks/subagent_history.py`）、`PreCompact`・`PostCompact`・`SessionStart`（matcher `compact`）・`UserPromptSubmit` に [compact-plus Hook](operations/compact-plus.md)（`.claude/hooks/compact_plus.py`）を登録します。compact-plus は履歴 Hook の前に実行され、要約の正本は `.harness/state/compact-plus/claude/threads/<thread-key>/checkpoint.json`、生の退避物は同じスレッドの `backups/` に置き、いずれも Git 管理外です。要約には親と同じ `claude` を `claude -p` で起動します。各 command は `"shell": "bash"` を明示し、Windows でも Git for Windows の bash で実行します。Codex の `commandWindows` に当たる分岐は持ちません。コードは Codex 版と共有せず、記録先は Codex と分けた `claude/records/` です。Claude の入力に `turn_id` がないため記録しません。さらに `PreToolUse`（matcher は `Bash`・`ArtifactData`・`Artifact`・`ArtifactComments`・`NotebookEdit`・`Write`・`Edit` など書込み・実行経路になりうるツール）に権限制御の Hook（`.claude/hooks/pretool_guard.py`）を登録します。入力の `agent_type` が `harness.toml` の `read_only_roles`（`investigate`、`review`）のときだけ、`Bash` を読み取り専用コマンドの許可リストに限り、`Artifact` 系などを拒否します（判定に失敗した場合も拒否）。`.claude/hooks/guard_rules.json` の規則（Codex rules の `prefix_rule` に当たる `prompt` と `forbidden`）は全役割に適用し、規則ファイルの不備は fail open です。補完であってセキュリティ境界ではなく、MCP の書込み系ツールなど Hook の対象外の経路や、`git diff` 系が設定依存で呼ぶ外部ドライバは残ります。また、`git -C <パス>` も許可しており、参照先の別リポジトリの `.git/config` にある `core.pager`・`diff.external`・`core.fsmonitor` などの設定を通じて外部コマンドが実行されるリスクも残ります。読み取り専用役割では、長オプションの省略形や `.env` 系・Python の直接起動を厳密に判定し、`uv run` は拒否します。

## 外部参照と文書の分離

共通の手順・規約は `.agents/skills/` と `.harness/docs/`、実行環境固有の役割登録・権限・Hook・MCP プラグインは `.codex/`・`.claude/` と `.agents/agents/`・`.agents/hooks.json`・`.agents/hooks/`・`.agents/plugins/` に分けます。導入先成果物、計画、経験知、実行時データの配置とファイル一覧は [詳細案内](harness-overview.md) にまとめます。

## 書込み抑制の範囲と限界

Claude の順序は読み取り専用役割判定、Bash rules です。読み取り専用役割の判定例外は拒否します。Antigravity は `.agents/agents/*.md` の `tools` 許可リストで役割制限し、`PreToolUse` ガードが機密パス保護と `guard_rules.json` を適用します（`run_command` 経由の書込み経路は残るため、起動指示と本文で補完します）。

Hook は誤操作防止の補助です。MCP など対象外のツールや間接的な書込みを網羅するセキュリティ境界ではありません。読み取り専用役割の許可リストも併用する制限です。

対象プロジェクトに導入する際は、この文書にシステム境界と主要コンポーネントを追記します。
