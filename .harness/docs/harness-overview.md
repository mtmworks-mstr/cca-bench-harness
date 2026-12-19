# ハーネスの詳細案内

導入手順は [README](../../README.md)、保護機構の共通仕様と限界は[構成文書](architecture.md#書込み抑制の範囲と限界)を参照してください。

## 成果物・計画・外部参照の配置

| 配置 | 用途 |
| --- | --- |
| `.agents/`・`.codex/`・`.claude/`・`.harness/` | 共有手順、環境別設定、検査機構 |
| `.harness/docs/` | 現行の設計・運用規約。導入先の主コンテンツと分離 |
| `docs/` など導入先が定める場所 | 導入先の主成果物。既存構成を維持 |
| `.harness/state/memory/` | Git 共有のセッション単位の中期記憶と選択された長期経験知 |
| `.harness/state/` の実行時領域、`.harness/.harness-results/` | 履歴・退避物・検査ログ。既定は Git 管理外。追跡する例外は `.harness/state/skills/.gitignore` で定める（repository-memory Skill の状態）。保持日数を過ぎたものは SessionStart Hook が削除する（[仕様](operations/log-cleanup.md)） |

外部の資料・抽出物は導入先で承認された保存先に置きます。

配備では配るファイルと領域を `.harness/deployed.lock` に記録します。記録には配備元のコミット（`source_commit`）、配備元のタグから求めた版（`source_version`。タグがなければ `null`、キーがなければこの項目を記録しない版で配備した）、配る範囲に未コミットの変更があったか（`source_dirty`）、配備日時（`deployed_at`）が入り、配備した版はこれらの値で確かめます。未コミット変更があれば既定で実配備は止まり、明示許可時は追跡済み対象を作業ツリーの内容で配って `source_dirty: true` と記録します。未追跡の通常 copy 対象は追跡されるまで配られません。導入先の追加規定は `.agents-docs/index.md`、検査設定は `.harness/config/harness.local.toml` に置き、目印付きファイルの独自の内容は領域の外に置きます。配布記録は導入先の Git で共有します。


旧版から再配備すると、旧 `.repository-docs/` の配布ファイルは obsolete として actions に表示され、未編集分は `--prune` で削除されます。編集済みの copy は pending に出ます。旧 `.repository-docs/local/index.md` は残るため、その内容を `.agents-docs/index.md` に移してください。

## ハーネスの範囲

ハーネスは `.agents/`・`.claude/`・`.codex/`・`.harness/`（`.harness/state/` を含む）・`.agents-docs/`・`AGENTS.md`・`CLAUDE.md`・`GEMINI.md` と、ルート README のハーネス案内です。導入先の主成果物はハーネスと区別し、検査対象への追加は導入先の要件に合わせて明示します。

## フォルダとファイルの案内

主要な配置と用途は次のとおりです。設定や手順の詳細は下のリンクから確認できます。

```text
.
├── AGENTS.md               # 共通の作業手順の入口（Codex・Antigravity が読む。Claude Code も import する）
├── CLAUDE.md               # Claude Code の入口（AGENTS.md を import）
├── GEMINI.md               # Antigravity の入口（固有の補足を記載）
├── .agents/                # 共通の作業手順と Antigravity の設定
│   ├── agents/             # Antigravity の 4 役割定義
│   ├── hooks.json          # Antigravity の PreToolUse ガード・記憶コンテキスト Hook 登録
│   ├── hooks/              # Antigravity 用 Hook 実装と規則
│   ├── plugins/            # Antigravity 用 MCP プラグイン（fetch）
│   └── skills/             # 共通の作業手順（正本）と環境別の起動手順
├── .claude/                # Claude Code の設定（役割定義、Skill ラッパー、履歴・権限制御 Hook）
│   ├── settings.json       # 権限設定（初期は .env 系の読み取り禁止）と履歴・compact-plus Hook の登録
│   ├── hooks/              # 履歴・compact-plus・権限制御 Hook の実装と ask / deny 規則
│   ├── agents/             # 4 役割の定義
│   └── skills/             # ハーネスの薄いラッパー（4役割、repository-memory、agent-dispatch）
├── .codex/                 # Codex 本体の設定
│   ├── config.toml         # サブエージェント共通設定と能力制御の設定例
│   ├── agents/            # Codex の役割定義
│   ├── rules/              # サンドボックス外での実行を許可するルール
│   ├── hooks.json          # 初期有効の履歴・compact-plus Hook
│   └── hooks/              # 各 Hook の実装と要約資材
├── .harness/               # このテンプレート独自の検査機構と状態
│   ├── docs/               # ハーネスの文書と規約
│   ├── config/             # 検索範囲・検査コマンドなどの設定
│   ├── scripts/            # 検索・構造検査・コマンド実行
│   ├── tests/              # ハーネス自身のテスト
│   └── state/              # 共有経験知と Git 管理外の実行時ステート
│       ├── memory/         # Git 共有の経験知・索引
│       │   └── context/    # Git 管理外の記憶コンテキスト実行状態
│       ├── compact-plus/   # Git 管理外の圧縮前状態と退避物
│       ├── skills/         # スキルの実行時ステート（既定は Git 管理外。例外は .gitignore で定める）
│       └── subagent-history/ # Git 管理外の履歴メタデータ
├── .agents-docs/          # リポジトリ固有の指示と文書
├── pyproject.toml          # Python 要件と開発環境の設定
├── .python-version         # 使用する Python バージョン
├── uv.lock                 # Python 依存関係のロックファイル
├── .gitignore              # ローカル生成物などの共有除外
└── .gitattributes          # 改行コードとバイナリ属性の共有設定
```

### 旧 `.repository-state/` からの状態の移行

以前の版は共有経験知と実行状態を `.repository-state/` に置いていました。現在は `.harness/state/` に置きます（旧 `.repository-state/memory-context/` は、さらに前の版の置き場所です）。移すのは同じ相対パスの次のものだけで、`.repository-state/` の他の実行データは引き継ぎません。

- Git で共有する記録：`memory/long-term/`、`memory/sessions/`、`skills/repository-memory/`、`memory/README.md`、`memory/context/README.md`。
- 5つの `.gitignore`：`memory/.gitignore`、`memory/context/.gitignore`、`skills/.gitignore`、`compact-plus/.gitignore`、`subagent-history/.gitignore`。
- 索引（`index.md`・`index/`・`MEMORY.md`・`.build-state.json`）は引き継がず、新位置で `harness.py memory build` により再生成します。

Git 更新や再配備の前に、対象リポジトリで動く全エージェントセッションと索引生成を停止し、対象外のシェルから作業してください。旧新の両方に状態がある場合、稼働状態が不明な場合、またはファイルの競合がある場合は中止して所有者に確認してください。導入先固有の追跡済み・追跡外・無視（ignored）のファイルは区分ごとに別に保全し、勝手に削除しません。

1. `.repository-state/` 全体をリポジトリ外のアクセス制限された場所にコピーし、相対パス・種類・ハッシュを照合します。追跡外のうち導入先で保持するもの（未コミットの `sessions/` の要約や改善計画など）は区分を分けて一覧にします。旧 `.gitignore` が消える前に完了してください。
2. Git 更新または再配備で新しい `.harness/state/` の保持ファイルを配置します。旧 `.repository-state/` の配布ファイルは、配備記録があり `--prune` 指定かつ未編集の場合に限り個別に削除され、その他は既存の obsolete・pending の扱いに従います。予期しない結果では停止します。
3. 導入先で追跡している `.repository-state/memory/long-term/`・`sessions/`・`skills/repository-memory/` は、同じ相対パスで `.harness/state/` へ `git mv` します。保持記録の相対リンクは階層が1つ深くなるため、`../` を1つ足して補正します（本文・ID・front matter は変えません）。保持する追跡外の記録も、所有者が内容を確認して同じ区分の新位置へ移します。
4. 新位置の ignore が状態を無視することを `git check-ignore -v -- .harness/state/memory/context/example.json` で確認します。`harness.py memory build` で索引を再生成し、追跡外のうち保持するものの相対パスとハッシュが記録と一致することを確認してから再開します。README と `.gitignore` は状態の比較対象に含めません。
5. 旧 `.repository-state/` は、再開後の確認が済むまで保護コピーを残し、不要になった実行データ（`context/` の JSON・lock、履歴、compact 状態など）だけを所有者が削除します。

途中で失敗した場合は停止を維持し、状態を上書きせず保護コピーと差分を確認してください。必要なら旧構成と旧 ignore を復元し、保護コピーから欠落した状態だけを旧位置に戻してハッシュを照合します。再開後の変更や競合があれば所有者が判断するまで停止します。

`.harness/` の配布は `config/`・`docs/`・`scripts/`・`tests/` の4ディレクトリと、`.harness/state/` の上記の `.gitignore`・`memory/README.md` だけを許可します。将来 `.harness/` 直下に新しいディレクトリを増やす場合は、マニフェストの include への追加が必要です。

### 共通の手順と Codex の役割

- [`AGENTS.md`](../../AGENTS.md): Codex と Antigravity が最初に読む案内図で、Claude Code も import します。作業に合う Skill と文書へ導き、役割の起動と親による結果統合を指示します。
- [`.agents/skills/`](../../.agents/skills): `delegate-investigate`（調査）、`delegate-implement`（実装）、`delegate-review`（レビュー）、`delegate-verify`（検証）の手順です。各 `SKILL.md` が環境共通の進め方を定め、`references/launch-codex.md`・`references/launch-claude.md`・`references/launch-antigravity.md` が環境別の起動手順を定めます。Codex では `.codex/agents/<役割>.toml` がモデル、推論強度、sandbox 設定、担当者向け指示を定めます。対応する役割名は `delegate-` を除いた名前です。[repository-memory](../../.agents/skills/repository-memory/SKILL.md) は役割を持たない補助 Skill で、`.harness/config/harness.toml` の `support_skills` が `SKILL.md` の frontmatter と、`SKILL.md`・`references/` のリンクだけを検査します。[agent-dispatch](../../.agents/skills/agent-dispatch/SKILL.md) も同じ補助 Skill で、Codex・Claude Code・Antigravity の間で相手側のメインエージェントへ直接依頼し、テーマごとに同じ子セッションを継続する手順とランナー（`scripts/dispatch.py`）を持ちます（Antigravity を子として起動する場合は既定読取り専用・`--allow-edit` でワークスペース編集許可、`--edit-path` 非対応）。
- [`.codex/config.toml`](../../.codex/config.toml): サブエージェント共通のプロジェクト設定です。4役割は `.codex/agents/` から個別登録なしで検出されます。承認・サンドボックス・能力制御の設定例もコメントで示します。
- [`.codex/hooks.json`](../../.codex/hooks.json): 初期有効の履歴・compact-plus Hook 設定。実装は [履歴 Hook](../../.codex/hooks/subagent_history.py) と [compact-plus Hook](../../.codex/hooks/compact_plus.py) です。compact-plus の運用は [専用手順](operations/compact-plus.md) を参照してください。
- Codex の `PreToolUse` は [ガード](../../.codex/hooks/pretool_guard.py) と [規則](../../.codex/hooks/guard_rules.json) を使います。`rules` は初期状態で空です。`forbidden` のコマンド接頭辞を拒否し、`prompt` の扱いと実配送は未確認です。
- Codex 設定サンプル（開発元のみ：`.agents-docs/examples/codex-config.sample.toml`）: 設定項目を調べるときの参考例です。このリポジトリの Codex 設定の正本は `.codex/config.toml`、ハーネス設定の正本は `.harness/config/harness.toml` です。

### Claude Code の手順と役割

- [`CLAUDE.md`](../../CLAUDE.md): Claude Code の入口。`AGENTS.md` を import し、Claude 固有の補足だけを置きます。
- [`.claude/agents/`](../../.claude/agents): `investigate`、`implement`、`review`、`verify` の役割定義です。モデル、推論強度（`effort`）、ツール制限を定め、本文は共通の `SKILL.md` を読む指示だけにしています。
- [`.claude/skills/`](../../.claude/skills): ハーネスの対象は `.harness/config/harness.toml` が定める4つの `delegate-*`、`repository-memory`、`agent-dispatch` の薄いラッパーです。Claude Code に同名の Skill を公開し、本文は共通正本への相対リンクと Read 指示だけにします。正本の `name` と `description` に引用符を含めて一致させ、正本更新時には同時に同期します。`harness.py` が登録対象のメタデータ、正本参照、本文長を検査します。規約は [運用規約](conventions.md) を参照してください。
- [`.claude/settings.json`](../../.claude/settings.json): 権限設定と Hook の登録です。権限で初期有効なのは `.env` 系の読み取り禁止で、他の例は Claude 設定サンプル（開発元のみ：`.agents-docs/examples/claude-settings.sample.md`） にあります。`SubagentStop` と `UserPromptSubmit` に履歴 Hook、`PreCompact`・`PostCompact`・`SessionStart`（matcher `compact`）・`UserPromptSubmit` に compact-plus を登録し、`Bash`・`Artifact` 系などの matcher で `PreToolUse` に権限制御 Hook（[pretool_guard.py](../../.claude/hooks/pretool_guard.py)、規則は [guard_rules.json](../../.claude/hooks/guard_rules.json)）を登録し、各 command に `"shell": "bash"` を明示します（Windows では Git Bash が必要）。実装は [履歴 Hook](../../.claude/hooks/subagent_history.py) と [compact-plus Hook](../../.claude/hooks/compact_plus.py)、運用は [履歴の手順](operations/subagent-history.md) と [compact-plus の手順](operations/compact-plus.md) を参照してください。compact-plus の要約には親と同じ `claude` を `claude -p` で起動します。自動圧縮の窓は `env` の `CLAUDE_CODE_AUTO_COMPACT_WINDOW` で 400000 に固定し、compact-plus の通知の分母（Hook の定数 `AUTO_COMPACT_WINDOW`）と連動させています。変えるときは両方を同じ値にします。
- 現在の役割定義は、4 役割とも仮設定で `sonnet`（Claude Code のモデル別名）/ `medium` です。`investigate` と `review` は `Write`・`Edit` などを、全役割が追加委譲（`Agent`）を禁止しています。モデルと推論強度は、導入先のアカウントと用途に合わせて変更してください。
- 読み取り専用の制限は、`disallowedTools` による `Write`・`Edit`・`NotebookEdit` の禁止と、PreToolUse Hook（[pretool_guard.py](../../.claude/hooks/pretool_guard.py)）による補完です。読み取り専用の判定は `agent_type` が `investigate` または `review` の呼び出しに適用し、`Bash` を読み取り専用コマンドの許可リスト（`git status|diff|log|show`、`ls`、`cat`、`rg`、`inspect_repo.py` など）に限ります。リダイレクト、コマンドの連結・置換、`rm`・`git push`・`python -c`、テストの実行は拒否され、`Artifact` 系、`PowerShell`、`Monitor` なども拒否します。許可リスト方式ですがパターンによる判定でありセキュリティ境界ではなく、`sort` と `git grep` は許可したオプションの完全一致だけを通し、`git`・`rg`・`tail` の危険な長オプションは省略形（`--out` など）も拒否します。Python の直接起動は `inspect_repo.py`（`search <語>`、`show <パス> <行>`）と `harness.py validate [--env codex|claude]` の既知の形だけで、Python とスクリプトは対象ルートの所定パスに限り、相対パスは Hook 入力の cwd がルートと一致するときだけ許可します。`uv run` は拒否します。`.env` 系（`.env.example` を除く）や `~/.ssh`・`~/.aws`・`/etc/shadow` などを名指しする引数、`tail -f` も拒否します（機密の判定は網羅ではありません）。`git log -p` や `git diff` は許可のままで、`diff.external`・textconv・gpg など設定依存の外部コマンドを呼びうるため、`--no-ext-diff --no-textconv` を付けない限り残る経路です。また、`git -C <パス>` も許可しており、参照先の別リポジトリの `.git/config` にある `core.pager`・`diff.external`・`core.fsmonitor` などの設定を通じて外部コマンドが実行されるリスクも残ります。MCP の書込み系ツールなど Hook の対象外の経路は残ります。起動指示の「実行してはいけない作業」に明記し、制約を報告させます。厳密にしたい環境では、`tools` の許可リスト化や sandbox を併用してください。規則ファイル `guard_rules.json` の `rules` に `pattern`（コマンドの接頭辞）、`decision`（`prompt` は確認、`forbidden` は拒否）、`justification` を書くと全役割とメインセッションの `Bash` に適用されます。`./.venv/Scripts/python.exe .claude/hooks/pretool_guard.py check-rules`（POSIX は `./.venv/bin/python`） で `match`・`not_match` の例を自己検査できます。Windows の Claude Code は Hook の拒否理由の日本語を文字化けさせて表示するため、理由は英数字で書いてください。親のモードが `acceptEdits` などのときは役割側の `permissionMode` が無視されるため、権限の絞り込みは `tools` と `disallowedTools` で行います。

### Antigravity の手順と役割

- [`GEMINI.md`](../../GEMINI.md): Antigravity の入口。`AGENTS.md` の自動読込に加えて、固有の補足と非対応機能の代替運用を置きます。
- [`.agents/agents/`](../../.agents/agents): `investigate`、`implement`、`review`、`verify` の役割定義です。`subagent: true`、`mainAgent: false`、モデル（現在の 4 役割は仮設定で `model: flash`。導入先のアカウントと用途に合わせて変更可能）、`tools` 許可リストを定め、本文は共通の `SKILL.md` を読む指示と制約を置きます。
- 起動手順と Skill 検出: 起動手順は各 `delegate-*` の `references/launch-antigravity.md` に従います。Antigravity は [`.agents/skills/`](../../.agents/skills) の正本（`SKILL.md`）を直接参照するため、ラッパーは使いません。
- `tools` を主軸とした権限制御: 全役割から `invoke_subagent` を除外して追加委譲を防ぎ、`investigate` と `review` は `edit_file`・`write_file` も除外して読み取り専用とします（`call_mcp_tool` などの MCP ツールは既定の MCP 継承で自動付与されるため、`tools` には記載しません）。`run_command` 経由の書込み経路や `verify` の書込み先限定（Git 管理外の検査ログのみ）は `tools` だけでは保証できないため、起動指示の「許可する作業」「実行してはいけない作業」と本文で補完します。
- [`.agents/plugins/`](../../.agents/plugins): Antigravity 用 MCP プラグインを置きます。[`fetch`](../../.agents/plugins/fetch/mcp_config.json) プラグインは `uvx mcp-server-fetch` を起動し、`investigate` が `call_mcp_tool`（`fetch_fetch` / `fetch`）で外部一次資料の原文を取得します。
- [`.agents/hooks.json`](../../.agents/hooks.json): `PreToolUse` に権限制御 Hook（[pretool_guard.py](../../.agents/hooks/pretool_guard.py)、規則は [guard_rules.json](../../.agents/hooks/guard_rules.json)）を、`SessionStart`・`PreInvocation`・`Stop` に記憶コンテキスト Hook（[memory_context.py](../../.agents/hooks/memory_context.py)）を登録します。各 Hook は `.agents/` を作業ディレクトリとして `--project ..` で実行されるため、`.agents/uv.cache/` の未管理生成を防ぐ目的で `--no-cache` を明示します。この4件は直接起動への移行を保留した例外です。`PreToolUse` 入力には `agent_type` 相当の識別情報がないため役割別のコマンド制限は行わず、`.env` 系（`.env.example` を除く）・機密パス保護と `guard_rules.json` の `run_command` 先頭トークン規則のみを担います（`justification` は Windows での文字化け防止のため英数字で書き、`./.venv/Scripts/python.exe -X utf8 .agents/hooks/pretool_guard.py check-rules`（POSIX は `./.venv/bin/python`） で自己検査できます）。
- `agent-dispatch`: Codex・Claude Code・Antigravity の 3 環境双方向に対応しています。Antigravity 親からの起動は `run_command` で `BypassSandbox: true` を指定し、Antigravity を子として起動する場合は既定読取り専用・`--allow-edit` でワークスペース編集を許可します（`--edit-path` 非対応、`command(*)` は拒否）。
- 非対応機能と代替運用: `subagent-history`（`SubagentStop`）・`compact-plus`（`PreCompact` / `PostCompact`）・`SubagentStart` には非対応です。履歴は `invoke_subagent` が返す `conversationId` と `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略箇所のみ `transcript_full.jsonl`）を直接確認し、子への記憶注入は親が `.harness/state/memory/index.md` から選んで渡し、圧縮対策は段階区切りのセッション分割・手動 `/compact`・計画書や Artifact への外出しで補います。

### 設計、知識、引き継ぎ

- [`.harness/docs/index.md`](index.md): 文書の入口。`.harness/docs/architecture.md` に現在の構成、`.harness/docs/conventions.md` に運用規約を置きます。リポジトリ固有の文書は `.agents-docs/` に置きます。
- `.harness/state/memory/index.md`: 長期経験知の索引（有効分だけを載せ、注入される入口）。`MEMORY.md` は反映済みを含む全件の一覧（重複判定用）。どちらも追跡しない生成物で、`harness.py memory build` と Hook が作る（[README](../../.harness/state/memory/README.md)）。`long-term/` は選択・統合した経験知、`sessions/` はセッション単位の中期記録です。共有適否を確認し、ユーザーが禁止していなければ親が既定で自動更新します。セッション内の短期記憶や Codex・Claude Code・Antigravity の個人用ローカルメモリとは別です。詳細は [保存方針](operations/repository-knowledge.md) を参照してください。

### 検索、検査、開発環境

- [`.harness/config/harness.toml`](../config/harness.toml): このリポジトリ用 CLI が読む検索範囲、構造要件、検査コマンドの設定。Codex 本体の設定ではありません。
- [`.harness/config/cleanup.toml`](../config/cleanup.toml): ログ・実行状態の保持期間つき削除の設定（`harness.toml` とは別の専用ファイル。仕様は [log-cleanup.md](operations/log-cleanup.md)）。
- [`.harness/scripts/inspect_repo.py`](../scripts/inspect_repo.py): 候補一覧から必要な行だけを読む検索 CLI。
- [`.harness/scripts/harness.py`](../scripts/harness.py): 設定と文書参照を検証し、設定済みコマンドを実行する CLI。
- [`.harness/tests/`](../tests): ハーネス自身のテスト。`check` の初期設定から呼ばれます。
- [`pyproject.toml`](../../pyproject.toml)、[`.python-version`](../../.python-version)、[`uv.lock`](../../uv.lock): Python の要件、`uv` の設定、依存関係の固定。
- [`.gitignore`](../../.gitignore): ローカル生成物と秘密情報を Git 管理から外す設定。

## 運用中の見直しと更新先

想定外の動作やタスクの変化があれば、原因と必要な制御を確認し、次の場所へ反映します。既存の説明を統合・置換し、同じ指示を複数箇所へ重複させないようにします。

| 更新する内容 | 更新先 |
|---|---|
| 確認済みの問題と再発防止の知見 | [`.harness/state/memory/`](../../.harness/state/memory/README.md)。反映して正本へ移した知見は、正本側を正とし、記憶は反映済みにする |
| 確定した設計・運用規約 | [`.harness/docs/`](index.md)。共通の入口や親の責務は [`AGENTS.md`](../../AGENTS.md) |
| 役割ごとの作業手順・担当者向け指示 | [各 Skill](../../.agents/skills) の `SKILL.md`（共通）と `references/launch-<環境>.md`（環境別）、各環境の役割定義（`.codex/agents/`・`.claude/agents/`・`.agents/agents/`） |
| 実行権限・能力・コマンド・Hook の制御 | Codex は [`.codex/`](../../.codex/config.toml)（役割別の sandbox 設定は `.codex/agents/`。親の実行時権限は上書きしない）、Claude Code は [`.claude/`](../../.claude/settings.json)（役割別の制限は `.claude/agents/`）、Antigravity は [`.agents/hooks.json`](../../.agents/hooks.json) と [`.agents/hooks/`](../../.agents/hooks)（役割別のツール制限は `.agents/agents/`、MCP プラグインは `.agents/plugins/`） |
| 検査コマンド・検索範囲・出力上限 | [`.harness/config/harness.toml`](../config/harness.toml) |

作業の委任と結果統合は [AGENTS.md](../../AGENTS.md)、役割ごとの進め方は各 Skill に従います。Codex の役割定義は `.codex/agents/<役割>.toml` に置き、モデル・推論強度・sandbox はそのファイルを正とします。sandbox は `investigate` と `review` が `read-only`、`implement` と `verify` が `workspace-write` です。いずれも導入先のアカウントと用途に合わせて変更できます。親セッションの実行時権限も適用され、役割だけでネットワーク接続が一律に有効になるわけではありません。

変更後は直接影響する範囲を確認します。検査が失敗したら完了条件に関係する原因を調べ、修正後は必要な確認だけを再実行します。`verify` が修正を要する失敗を見つけた場合は、親が要点を `implement` に渡します。記憶では観測と仮説を区別し、長期経験知には根拠と限界を残します。個人の好みや端末固有の情報は Codex・Claude Code・Antigravity のローカルメモリに置きます。複数の親セッションで同時に作業するときの調整は [並行作業の手順](operations/parallel-work.md) に従います。

## ローカル設定のマージ規則

導入先固有の検索除外、検査コマンド、独自 Skill 登録、利用環境の絞り込みは `.harness/config/harness.local.toml` に記載します。`.harness/scripts/harness.py` は正本 [`.harness/config/harness.toml`](../config/harness.toml) を読み込んだうえで、ローカル設定を次の規則で統合します。

| 区分 | 対象キー | 統合規則と制約 |
| --- | --- | --- |
| 既定値に連結される配列（12個） | `search.exclude_dirs`、`search.exclude_paths`、`structure.markdown_dirs`、`structure.required_files`、`structure.skills`、`structure.support_skills`、`structure.codex.required_files`、`structure.claude.required_files`、`structure.claude.wrapper_skills`、`structure.antigravity.required_files`、`structure.shared_content.files`、`checks.commands` | 既定値の配列の末尾にローカル設定の配列を連結する |
| 変更不可（3個） | `structure.claude.read_only_roles`、`structure.antigravity.read_only_roles`、`structure.shared_content.forbidden` | ローカル設定での指定は禁止（指定するとエラー） |
| 縮小のみ可能 | `structure.environments` | 配備元の空でない部分集合への縮小のみ可能。利用しない環境がある場合も、文書の参照を保つため全環境の配布ファイルを残し、参照先を除去しないこと（除去すると `validate` がリンク切れで失敗する） |
| その他の値・テーブル | 上記以外のスカラー値・配列・テーブル | スカラー値や上記以外の配列はローカル設定の値で置換する。TOML テーブルは再帰的に統合する |
