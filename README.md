<!-- harness:begin id=readme sha=f5b52d9943c053b05510306b6daab8b8276479b2 -->

旧版からの再配備では、旧 `.repository-docs/local/index.md` にある独自規定を `.agents-docs/index.md` に移してください。旧配布文書の扱いは[詳細案内](.harness/docs/harness-overview.md)を参照してください。

## ハーネス

このリポジトリには、Codex・Claude Code・Antigravity が共通で使うハーネスが入っています。作業手順による抑制と実行権限による制御を組み合わせ、指示された範囲を超えた変更や誤操作を抑えながら作業を進められます。

- 配備元: <https://github.com/mtmworks-mstr/cca-bench-harness>（不具合報告・改善提案）
- ライセンス: [MIT License](https://github.com/mtmworks-mstr/cca-bench-harness/blob/main/LICENSE)

### クイックスタート

導入直後は次の 3 ステップで準備と動作確認を行います。

1. **環境構築と Hook 有効化**: [.harness/docs/setup.md](.harness/docs/setup.md) の手順で仮想環境を作成し、利用する実行環境の Hook と役割モデルを有効化します。
2. **構造とテストの検査**: リポジトリのルートで `harness.py validate` と `harness.py check` を実行し、必須ファイル・参照リンク・単体テストが成功することを確認します。
3. **導入先の設定調整（必要時）**: 検索除外・追加検査・利用環境の絞り込みが必要な場合は、`.harness/config/harness.local.toml` と `.agents-docs/index.md` に設定します。

### 実装されている主な機能

| 機能 | 概要 | Codex | Claude Code | Antigravity |
| --- | --- | --- | --- | --- |
| **4役割サブエージェント委譲・作業前報告** | 親が調査・実装・レビュー・検証の 4 役割へ委譲し結果を統合。各ターン冒頭に変更許可の有無を作業前報告で明示 | 対応 | 対応 | 対応 |
| **誤操作ガード Hook（`PreToolUse`）** | コマンド規則や `.env`・機密パスの保護を実行前に検査（補助機能でありセキュリティ境界ではない。詳細は [構成文書](.harness/docs/architecture.md#書込み抑制の範囲と限界)） | 対応（コマンド規則） | 対応（読取り専用役割の制限・`.env` の `Read` 拒否・コマンド規則） | 対応（`.env`・機密パス保護・コマンド規則。役割制限は `tools` 許可リスト） |
| **チーム共有の経験知管理（`repository-memory`）** | セッションの中期記憶・長期経験知を管理し、開始時に索引を自動注入 | 対応（`SessionStart` / `SubagentStart` / `Stop`） | 対応（`SessionStart` / `SubagentStart` / `Stop`） | 一部代替（`SubagentStart` 非対応のため親が `.harness/state/memory/index.md` から選択渡し） |
| **会話圧縮の保全・復旧（`compact-plus`）** | 圧縮前に履歴バックアップと状態要約を保存し、圧縮後に復旧情報を注入 | 対応（自動 Hook） | 対応（自動 Hook） | 代替運用（段階区切りの分割・手動 `/compact`・計画書外出し） |
| **サブエージェント履歴管理（`subagent-history`）** | サブエージェント終了時に参照先を記録し、必要時に `list` / `show` CLI で確認 | 対応（自動 Hook・CLI） | 対応（自動 Hook・CLI） | 代替運用（`conversationId` と `transcript.jsonl` を直接参照） |
| **異種 CLI 間直接依頼（`agent-dispatch`）** | Codex・Claude Code・Antigravity の間で相手側メインエージェントへ直接依頼し、セッションを継続 | 対応 | 対応 | 対応（`--allow-edit` 対応） |
| **検索・構造検査 CLI** | 候補絞り込み検索（[`inspect_repo.py`](.harness/scripts/inspect_repo.py)）と構造検査・コマンド実行（[`harness.py`](.harness/scripts/harness.py)） | 対応 | 対応 | 対応 |

### サブエージェントの定義とモデル

調査・実装・レビュー・検証の 4 役割（`investigate`・`implement`・`review`・`verify`）は、環境ごとの定義ファイルで動きます。初期値は 4 役割とも同じで、親より低コストのモデルを指定しています。

| 環境 | 定義の場所 | 初期のモデル / 推論強度 | 変更するキー |
| --- | --- | --- | --- |
| Claude Code | [`.claude/agents/`](.claude/agents/) | `sonnet` / `medium` | `model`、`effort` |
| Codex | [`.codex/agents/`](.codex/agents/) | `gpt-6.1-terra` / `medium` | `model`、`model_reasoning_effort` |
| Antigravity | [`.agents/agents/`](.agents/agents/) | `flash`（低コストモデルの呼び出し） | `model` |

導入先のアカウントで使えるモデルや、費用と品質の方針に合わせて、役割ごとに変更できます。ただし、ハーネスの更新時に初期値へ戻るため、更新後に設定し直してください。

- **Codex はモデル名を固定で指定しています。** 新しいモデルが出ても自動では切り替わらないため、定期的に見直してください。

> [!NOTE]
> **利用前に知っておくこと（ナレッジ収集の「記録の促し」）**
>
> 3 環境とも初期有効の `Stop` Hook により、**一定ターン（既定 10 ターン）ごと**、または編集・エラー・サブエージェント使用・5 回以上のツール呼出しなどの**作業兆候があるターン（初回兆候時は即時、以降は既定 3 ターン間隔）**に、summary 未更新のまま**合計最大 3 回**まで、エージェントへ経験知の記録を促す指示が自動送出されます（チャット上に記録確認・促しとして現れることがあります）。
>
> - **頻度変更・実質停止**: [.agents/skills/repository-memory/references/stop-nudge.json](.agents/skills/repository-memory/references/stop-nudge.json) の各キーを **1 以上の整数** に変更します（`0` 以下を指定すると初期値に戻るため、実質停止したい場合は極端に大きい整数を指定します）。
> - **セッション単位の抑止**: チャット内で「このセッションでは保存しない」等と明示すれば、そのセッションでの記録保存を止められます。

### ユーザー定義の規定・指示書・設定の置き場

ハーネスが管理するファイルは、ハーネスの更新時に置き換わります。独自の規定・指示・設定は、右側の導入先の領域に置いてください。

```mermaid
flowchart LR
  subgraph Harness["ハーネス管理領域（編集しない・更新時に置き換わる）"]
    H1["ハーネスが配置したファイル（例外: サブエージェント定義は変更できるが更新時に初期値へ戻る。記録の促しの設定は変更でき、更新後も維持される）"]
    H2["目印付きファイルの内側（harness:begin 〜 harness:end）"]
    H3[".harness/deployed.lock（編集・削除しない）"]
  end
  subgraph Custom["導入先カスタマイズ領域（自由に追加・編集可）"]
    C1["独自規定・例外: .agents-docs/index.md"]
    C2["追記領域: AGENTS.md / CLAUDE.md / GEMINI.md の harness:end 外側"]
    C3["検査・環境設定: .harness/config/harness.local.toml"]
    C4["独自 Skill: .agents/skills/独自Skill名/"]
    C5["導入先所有: pyproject.toml / uv.lock / .python-version"]
    C6["環境設定・個人設定: .codex/config.toml 外側 / .claude/settings.local.json"]
  end
```

#### 目的別カスタマイズ逆引き表

| 目的 | 置き場と書き方 | 備考・制約 |
| --- | --- | --- |
| プロジェクト独自の規定・指示書・Skill 例外・独自文書リンク | `.agents-docs/index.md` | 導入先が管理する規定ファイル |
| エージェント共通の案内・指示の追記 | [`AGENTS.md`](AGENTS.md) | `<!-- harness:end id=agents -->` より下に追記 |
| Claude Code / Antigravity 固有の指示の追記 | [`CLAUDE.md`](CLAUDE.md) / [`GEMINI.md`](GEMINI.md) | 各ファイルの `harness:end` より下に追記 |
| 検索除外・追加検査・利用環境の絞り込み・独自 Skill 登録 | `.harness/config/harness.local.toml` | 詳細と全キーのマージ規則は [ローカル設定のマージ規則](.harness/docs/harness-overview.md#ローカル設定のマージ規則) を参照 |
| 独自 Skill 本体 | `.agents/skills/<名前>/` | 必要に応じて `.harness/config/harness.local.toml` の `structure.skills` 等へ登録 |
| Codex の MCP・設定テーブル追加 | [`.codex/config.toml`](.codex/config.toml) | `# harness:end id=codex-config` より下に `[mcp_servers.<名前>]` 等のテーブルのみ追加。ルート値変更は[ハーネスの Issues](https://github.com/mtmworks-mstr/cca-bench-harness/issues) へ提案 |
| 個人設定（Git 非共有） | `.claude/settings.local.json`、Antigravity ローカル設定 | 共有設定（[`.claude/settings.json`](.claude/settings.json)）やハーネス自体の修正は[ハーネスの Issues](https://github.com/mtmworks-mstr/cca-bench-harness/issues) へ提案 |

### ドキュメントの入口

| 目的 | 参照先 |
| --- | --- |
| 環境構築・Hook 有効化・検査コマンド・Python 3.10 対応 | [.harness/docs/setup.md](.harness/docs/setup.md) |
| 詳細構成・ファイル一覧・ローカル設定のマージ規則・更新先 | [.harness/docs/harness-overview.md](.harness/docs/harness-overview.md) |
| 運用文書の索引 | [.harness/docs/index.md](.harness/docs/index.md) |
| ハーネスの情報の流れ・各環境の権限制御と限界 | [.harness/docs/architecture.md](.harness/docs/architecture.md) |
| 運用規約（変更・検索・検査・セッション分割） | [.harness/docs/conventions.md](.harness/docs/conventions.md) |
| 経験知・記憶フォルダの構成と生成物の扱い | [.harness/state/memory/README.md](.harness/state/memory/README.md) |

※ 長期経験知の索引 `.harness/state/memory/index.md` と全件一覧 `.harness/state/memory/MEMORY.md` は Hook・CLI が生成する追跡対象外ファイルです。

### Git で共有する範囲

| カテゴリ | 共有する（Git 追跡対象） | 共有しない（ローカル専用・生成物） |
| --- | --- | --- |
| **指示・入口・文書** | `AGENTS.md`、`CLAUDE.md`、`GEMINI.md`、`.harness/docs/`、`.agents-docs/` | — |
| **環境設定・Hook・Skill** | `.agents/agents/`・`hooks.json`・`hooks/`・`plugins/`・`skills/`、`.claude/settings.json`・`agents/`・`skills/`・`hooks/`、`.codex/` の設定と Hook | `.claude/settings.local.json`、Antigravity 個人ローカル設定 |
| **ハーネス本体・配布記録** | `.harness/config/`・`scripts/`・`tests/`・`deployed.lock` | `.harness/.harness-results/` |
| **経験知・記憶** | `.harness/state/memory/`（本文と `README.md`・`.gitignore`）、`.harness/state/skills/.gitignore` とそれが例外として定めるファイル | `.harness/state/memory/` の生成物（`index.md`・`index/`・`MEMORY.md`・`.build-state.json`） |
| **実行時状態・環境** | `pyproject.toml`、`.python-version`、`uv.lock`、`.gitignore` | `.harness/state/` の実行時ファイル（`skills/` の例外を除く）、`.venv/`、`__pycache__/`、`.env` と `.env.*`、秘密鍵・証明書 |
<!-- harness:end id=readme -->
