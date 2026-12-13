<!-- harness:begin id=readme sha=522ba4fe66435daddbf52a008a4e1abadd92ccbe -->
## ハーネス

このリポジトリには、Codex・Claude Code・Antigravity が共通で使うハーネスが入っています。環境構築と検査コマンドは `.repository-docs/setup.md` を参照してください。

### ハーネスの変更と追加

ハーネス部分は変更しないでください。`.harness/deployed.lock` の `files` に記録された copy・render のファイル（seed と obsolete を除く）と、各ファイルの `harness:begin` から `harness:end` までの内側が対象です。編集すると次の配備で衝突し、人の判断が必要になります。`pyproject.toml`・`uv.lock`・`.python-version` は導入先の所有です。

- 導入先の規定、Skill の例外、文書へのリンクは `.repository-docs/local/index.md` に書き、案内図への追記は `AGENTS.md` の領域の外に書きます。
- 検索除外、追加の検査、独自の Skill や文書のディレクトリは `.harness/config/harness.local.toml` に設定します。独自の Skill は `.agents/skills/<名前>/` に置き、必要なら `structure.skills` などに登録します。
- local 設定では `search.exclude_dirs`・`search.exclude_paths`、`structure.markdown_dirs`・`structure.required_files`・`structure.skills`・`structure.support_skills`・`structure.codex.required_files`・`structure.claude.required_files`・`structure.claude.wrapper_skills`・`structure.antigravity.required_files`・`structure.shared_content.files`、`checks.commands` の配列が既定値に連結されます。`structure.claude.read_only_roles`・`structure.antigravity.read_only_roles` と `structure.shared_content.forbidden` は変更できません。`structure.environments` は空でない部分集合への縮小のみ可能です。それ以外の値は置換し、テーブルは再帰的に統合します。利用しない環境がある場合も、文書の参照を保つため全環境の配布ファイルを残し、`structure.environments` を利用する環境だけに縮小します。参照先のファイルを除去すると `validate` はリンク切れで失敗します。
- Codex の設定は `.codex/config.toml` の領域の外に `[mcp_servers.<名前>]` などのテーブルだけを書きます。ルートの値を変更したい場合は配備元へ提案します。Claude Code の個人設定は `.claude/settings.local.json` に置き、共有設定 `.claude/settings.json` の変更は配備元へ提案します。Antigravity の個人設定・ローカル状態はローカル環境に置き、`GEMINI.md` への追記は領域の外に書きます。ハーネス自体の修正も配備元へ提案します。

`.harness/deployed.lock` は導入先の Git で共有し、手で編集・削除しないでください。変更すると次の配備で未編集の判定ができなくなります。導入後は `.repository-docs/setup.md` に従い `validate` と `check` を実行します。

### 文書と配置の入口

- 詳細構成は `.repository-docs/harness-overview.md`、文書索引は `.repository-docs/index.md`、構成は `.repository-docs/architecture.md`、運用規約は `.repository-docs/conventions.md` を参照します。
- 記憶は `.repository-state/memory/README.md` を参照します。長期経験知の索引 `.repository-state/memory/index.md` と全件一覧 `.repository-state/memory/MEMORY.md` は生成物です。

### Git で共有する範囲

- 共有するもの: `AGENTS.md`、`CLAUDE.md`、`GEMINI.md`、`.agents/agents/`・`hooks.json`・`hooks/`・`skills/`、`.claude/settings.json`・`agents/`・`skills/`・`hooks/`、`.codex/` の設定と Hook、`.harness/config/`・`scripts/`・`tests/`・`deployed.lock`、`.repository-docs/`、`.repository-state/memory/`（索引などの生成物を除く）、`.repository-state/skills/.gitignore` と、それが例外として定めるファイル、`pyproject.toml`、`.python-version`、`uv.lock`、`.gitignore`。
- 共有しないもの: `.harness/.harness-results/`、`.venv/`、`__pycache__/`、`.env` と `.env.*`、秘密鍵や証明書、`.claude/settings.local.json`、`.repository-state/` の実行時ファイル（`skills/` は `.gitignore` が定める例外を除く）と、記憶の生成物（`index.md`・`index/`・`MEMORY.md`・`.build-state.json`）。認証情報、個人設定、生ログはローカルに置きます。
- 共有対象の文書や設定にも、秘密、個人情報、生ログを混ぜないでください。例外は、記憶の front matter `author` の git ユーザー名だけです（コミットの author と同じ値で、Git 履歴で共有済み）。コミット前に変更内容を確認してください。
<!-- harness:end id=readme -->
