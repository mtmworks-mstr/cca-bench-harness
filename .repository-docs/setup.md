# 環境構築と検査

## 前提条件

- 実行環境: Codex CLI、Claude Code、または Antigravity。導入する環境のぶんだけ用意すれば足ります。
- `uv`: 仮想環境の作成と同期に使います。
- Python: 開発元の `pyproject.toml` は `>=3.10`、`.python-version` は `3.10` です。開発元で未導入なら `uv --cache-dir <repository-root>/uv.cache python install 3.10` を実行してください。導入先は全検査の成功を条件に 3.10 を使えます。3.9 以下は対象外です。
- `git`: Claude Code の Hook は `CLAUDE_PROJECT_DIR` をルートとして使い、未設定のときだけ `git rev-parse --show-toplevel` で求めます。
- Antigravity の Hook（`.agents/hooks.json`）: 作業ディレクトリが `.agents/` 固定で起動するため、コマンドに `uv run --no-cache --project ..` を明示し、`.agents/uv.cache/` の未管理生成を防ぎます。この4件は直接起動への移行を保留した例外です。事前に同期済みの仮想環境とオフラインキャッシュが必要で、Git Bash は不要です。
- Git for Windows（Git Bash）: Windows で Claude Code を使う場合に必要です。Claude の Hook 設定は `"shell": "bash"` を明示しており、Git Bash がない環境では Hook が失敗します。
- Codex CLI または `claude`: compact-plus が要約のために起動します。Codex 版は追加の `codex exec` を使うため Codex CLI が必要で、Claude Code 版は親と同じ `claude` を使います。
- ネットワーク: 初回の `uv sync` だけ通信が必要です。通常の検査は準備済み環境の Python を直接実行し、同期しません。
- OS: Windows（PowerShell）と Linux（Bash）のどちらでも、次の例のコマンドを実行できます。macOS は対象外です。

## このテンプレートを試す

[前提条件](#前提条件)を満たしたうえで、このリポジトリのルートで次を実行します。`<repository-root>` はこのルートの絶対パスです。Windows の例を示します。POSIX では `./.venv/Scripts/python.exe` を `./.venv/bin/python` に替えます。

```text
uv --cache-dir <repository-root>/uv.cache sync
./.venv/Scripts/python.exe --version
./.venv/Scripts/python.exe -X utf8 .harness/scripts/inspect_repo.py search harness
./.venv/Scripts/python.exe -X utf8 .harness/scripts/inspect_repo.py show AGENTS.md 1
./.venv/Scripts/python.exe -X utf8 .harness/scripts/harness.py validate
./.venv/Scripts/python.exe -X utf8 .harness/scripts/harness.py check
```

- `uv sync` は `.python-version` と `pyproject.toml`、`uv.lock` に従う仮想環境を用意します。Python がない場合は同期を実行してから検査します。
- `search` は一致したファイルと最初の行番号を一覧にし、`show` は指定行の周辺だけを表示します。結果が上限に達したら検索語や対象を絞ります。
- `validate` は設定、必須ファイル、役割定義、文書の参照先、共通ファイルへの環境固有の記述の混入などを検査します。`--env codex`、`--env claude`、`--env antigravity` を付けると、共通部分とその環境だけを検査します（省略時は設定済みの全環境）。`check` は構造検査に加え、設定済みのコマンドを実行します。
- `check` の生出力は `.harness/.harness-results/` の実行別ディレクトリに残ります。失敗時は要約から該当ログを確認します。検査コマンド、検索範囲、表示上限、ログ先の正本は `.harness/config/harness.toml` です。

## 導入先で Python 3.10 を使う

製品の既存の `requires-python` とグループ設定を維持します。開発元の定義をコピーした場合は `>=3.10` です。3.10 方式では、既存の `pyproject.toml` の有無や `.python-version` がコピー・keep・pending のどれになったかにかかわらず、`.python-version` を使用する 3.10 に合わせ、uv が実際に使う Python も 3.10 であることを確認します。製品とハーネスの環境を分け、ハーネス用に 3.10 を使う方法もあります。

Python 3.10 で有効な `tomli` の既存指定と lock 版を確認します。1.1.0 以上がロック済みなら重複追加せず、1.1.0 未満なら製品側を無断で変更せず未完として報告します。必要なら配置先で次を実行し、旧式の `tool.uv.dev-dependencies` がある場合を含め、追加先を確認します。本番依存の既存指定は移動・削除しません。

```bash
uv --cache-dir <配置先>/uv.cache add --dev --offline --no-python-downloads "tomli>=1.1.0; python_version < '3.11'"
```

以下は配置先の絶対パスを展開した Windows の例です。POSIX では `<配置先>/.venv/bin/python` を使います。初回・再配備時と以降の同期・環境再作成時には、dev グループまたは旧式 dev 依存があれば、配置先で dev を明示同期します。通常同期などで dev が外れた場合も検査前に復旧します。製品用途の同期設定は維持します。

```bash
uv --cache-dir <配置先>/uv.cache sync --locked --offline --no-python-downloads --group dev
<配置先>/.venv/Scripts/python.exe -c "import tomli"
<配置先>/.venv/Scripts/python.exe -X utf8 <配置先>/.harness/scripts/harness.py validate
<配置先>/.venv/Scripts/python.exe -X utf8 <配置先>/.harness/scripts/harness.py check
```

有効な既存の本番 `tomli` が条件を満たし、dev グループも旧式 dev 依存もない場合は、最初の同期コマンドを `uv --cache-dir <配置先>/uv.cache sync --locked --offline --no-python-downloads` に替えて本番依存を同期し、続く import と検査を実行します。本番依存は移動・削除しません。

必要な Python やオフラインキャッシュがない場合、自動取得せず未完として止めます。依存準備や検査の失敗も未完です。3.11 以上では標準の `tomllib` を使いますが、未試験の全バージョンを保証するものではありません。

