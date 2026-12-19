# 環境構築と検査

このマニュアルは、導入先リポジトリおよびテンプレート開発元での仮想環境構築、Hook・モデルの有効化、および構造検査・テストの実行手順を案内します。

## セットアップ全体フロー

```mermaid
flowchart LR
  S1["1. 前提条件の確認"] --> S2{"Python の版判定"}
  S2 -->|"3.11 以上"| S3["2. uv sync で仮想環境作成"]
  S2 -->|"3.10 同居方式"| S3B["Python 3.10 と tomli 準備"]
  S3B --> S3
  S3 --> S4["3. 利用環境の Hook 信頼・モデル確認"]
  S4 --> S5["4. validate と check の実行"]
```

## 前提条件

### 共通の必須要件

- **`uv`**: 仮想環境の作成と依存同期に使います。
- **Python 3.10 以上（3.9 以下は対象外）**: 開発元の `pyproject.toml` は `>=3.10`、`.python-version` は `3.10` です。開発元で未導入なら `uv --cache-dir <repository-root>/uv.cache python install 3.10` を実行してください。導入先は全検査の成功を条件に 3.10 を使えます（3.10 の手順は [導入先で Python 3.10 を使う場合](#導入先で-python-310-を使う場合) を参照）。
- **`git`**: Hook のリポジトリルート解決（`git rev-parse --show-toplevel`）や検査の前提として必要です。
- **ネットワーク**: 初回の `uv sync` のみ通信が必要です。通常の検査は準備済み環境の Python を直接実行し、同期しません。ただし Antigravity の `investigate` が外部調査に使う `.agents/plugins/fetch/`（`uvx mcp-server-fetch`）は、初回実行時のパッケージ取得および対象 URL へのアクセスにネットワーク通信が必要であり、オフライン環境では利用できません。
- **対応 OS**: Windows（PowerShell）と Linux（Bash）に対応します。macOS は対象外です。

### 実行環境別の追加要件

利用する実行環境（Codex CLI、Claude Code、Antigravity）のぶんだけ要件を満たしてください。

| 項目 | Codex CLI | Claude Code | Antigravity |
| --- | --- | --- | --- |
| **ルート特定と Hook 起動** | セッション cwd と `git rev-parse --show-toplevel` で解決し、`.venv` の Python を直接起動 | `CLAUDE_PROJECT_DIR` を優先し、未設定時のみ `git rev-parse --show-toplevel` で解決 | `.agents/` 固定の cwd から `uv run --no-cache --project ..` で起動 |
| **Git for Windows（Git Bash）** | 不要 | **Windows では必須**（Hook 設定に `"shell": "bash"` を明示しており、無い環境では失敗） | 既存の Hook では不要。`.venv` 欠落の通知 Hook を使うなら Windows で必要（無くても既存の Hook の動作は変わらず、通知が出ないだけ） |
| **`compact-plus` 要約用 CLI** | **Codex CLI**（追加の `codex exec` を起動） | **`claude` CLI**（親と同じ `claude` を起動） | 不要（`compact-plus` 非対応） |
| **キャッシュ・事前同期** | 通常の `uv sync` 済み仮想環境 | 通常の `uv sync` 済み仮想環境 | **同期済み仮想環境とオフラインキャッシュが事前必須** |

<details>
<summary>内部補足: Antigravity Hook（.agents/hooks.json）の起動オプションについて</summary>

Antigravity の Hook（`.agents/hooks.json`）は作業ディレクトリが `.agents/` 固定で起動するため、コマンドに `uv run --no-cache --project ..` を明示し、`.agents/uv.cache/` の未管理生成を防いでいます。この 4 件は直接起動への移行を保留した例外であり、事前に同期済みの仮想環境とオフラインキャッシュが必要で、Git Bash は不要です（`.venv` 欠落の通知 Hook は別で、Windows では Git Bash を使います。上の表を参照）。

</details>

## 環境構築と検査の実行

[前提条件](#前提条件)を満たしたうえで、リポジトリのルートで順に実行します。`<repository-root>` は対象リポジトリのルートの絶対パスに置き換えてください。

> [!NOTE]
> 導入先で Python 3.10 を使う場合は、Step 1 の代わりに [導入先で Python 3.10 を使う場合](#導入先で-python-310-を使う場合) の依存確認と同期手順を実行してください。

### Step 1: 仮想環境の作成と同期

`.venv` は Git 管理外なので、clone と `git worktree` で作ったブランチのルートごとに、作業の前に次を実行します。`.venv` が無いと Hook が動かず、セッション開始時とツール使用時（Antigravity はセッション開始時のみ）に通知が出ます。通知が出たときは、利用者の許可を得てから実行します。

**Windows（PowerShell）**

```powershell
uv --cache-dir <repository-root>/uv.cache sync
./.venv/Scripts/python.exe --version
```

**Linux（Bash）**

```bash
uv --cache-dir <repository-root>/uv.cache sync
./.venv/bin/python --version
```

### Step 2: リポジトリ内検索 CLI の動作確認

**Windows（PowerShell）**

```powershell
./.venv/Scripts/python.exe -X utf8 .harness/scripts/inspect_repo.py search harness
./.venv/Scripts/python.exe -X utf8 .harness/scripts/inspect_repo.py show AGENTS.md 1
```

**Linux（Bash）**

```bash
./.venv/bin/python -X utf8 .harness/scripts/inspect_repo.py search harness
./.venv/bin/python -X utf8 .harness/scripts/inspect_repo.py show AGENTS.md 1
```

### Step 3: 構造検査とチェック実行

**Windows（PowerShell）**

```powershell
./.venv/Scripts/python.exe -X utf8 .harness/scripts/harness.py validate
./.venv/Scripts/python.exe -X utf8 .harness/scripts/harness.py check
```

**Linux（Bash）**

```bash
./.venv/bin/python -X utf8 .harness/scripts/harness.py validate
./.venv/bin/python -X utf8 .harness/scripts/harness.py check
```

### コマンドと設定の早見表

| コマンド・設定 | 役割と補足 |
| --- | --- |
| `uv sync` | `.python-version`・`pyproject.toml`・`uv.lock` に従い仮想環境を用意します。Python が無い場合は同期を実行してから検査します |
| `inspect_repo.py search` / `show` | `search` は一致したファイルと最初の行番号を一覧にし、`show` は指定行の周辺だけを表示します。結果が上限に達したら検索語や対象を絞ります |
| `harness.py validate` | 設定、必須ファイル、役割定義、文書の参照先、共通ファイルへの環境固有記述の混入などを検査します。`--env codex`・`--env claude`・`--env antigravity` を付けると共通部分とその環境だけを検査します（省略時は設定済みの全環境） |
| `harness.py check` | 構造検査に加え、設定済みのコマンドを実行します。生出力は `.harness/.harness-results/` の実行別ディレクトリに残るため、失敗時は要約から該当ログを確認します |
| [`.harness/config/harness.toml`](../config/harness.toml) | 検査コマンド、検索範囲、表示上限、ログ先の正本です（導入先の変更は `.harness/config/harness.local.toml` に記載） |
| [`.harness/config/cleanup.toml`](../config/cleanup.toml) | ログ・実行状態の保持日数（`default_days`、対象ごとの `days`）、実行間隔、有効・無効の設定です（`harness.toml` とは別ファイル。導入先の変更は任意の `cleanup.local.toml` に記載）。変えられる値と手動実行は [ログ・実行状態の保持期間つき削除](operations/log-cleanup.md) を参照してください |

## 実行環境ごとの有効化手順

### Codex で Hook と役割を有効にする手順

1. **信頼済みプロジェクト化とルート固定起動**: 導入先リポジトリを Codex で信頼済みプロジェクトにし、ルートを固定して起動します。信頼されていないプロジェクトでは `.codex/config.toml` や役割定義・Hook が読み込まれません。
   ```text
   codex -C <repo>
   ```
2. **事前の `uv sync` 完了**: `.codex/hooks.json` が `.venv` の Python を直接起動するため、Codex 起動前に仮想環境の作成と同期を済ませておきます。
3. **`/hooks` での確認と信頼**: Codex セッション内で `/hooks` を開き、初期有効の Hook コマンドを確認して信頼（trust）します。設定や信頼を行った後は、**新しいスレッド**で動作を確認してください（進行中のスレッドには反映されない場合があります）。
4. **Hook 機能の有効化設定（無効時のみ）**: CLI 側で Hook 機能が無効になっている場合は、ユーザー設定（`~/.codex/config.toml` 等）の `[features]` で `hooks = true` を設定します（利用中の Codex CLI の版によっては既定で有効です。最新の仕様は公式ドキュメント `https://learn.chatgpt.com/docs/hooks` を参照してください）。
5. **モデルの利用可否確認**: `.codex/agents/<役割>.toml` に記載されたモデルがメンバーのアカウントで利用できるか確認し、使えない場合は利用可能なモデルへ変更します。

### Claude Code / Antigravity の確認ポイント

- **Claude Code**: リポジトリのルートから起動します（サブディレクトリから起動すると Hook が発火しないことがあります）。`/hooks` で初期有効の Hook を確認・信頼して新しいスレッドで動作を確かめ、`.claude/agents/` の各役割のモデルと推論強度（初期仮設定は `sonnet` / `medium`）がアカウントで利用可能か確認してください。
- **Antigravity**: `.agents/hooks.json` の内容を確認し、`.agents/agents/*.md` のモデル（初期仮設定は `model: flash`）が利用可能か確認してください。外部調査（`investigate`）は `.agents/plugins/fetch/`（`uvx mcp-server-fetch`）を使用するため、初回実行時はパッケージ取得と対象 URL 取得のためにネットワーク接続が必要です（オフライン環境では利用不可）。`fetch` MCP の実行許可は既定どおり手動承認（必要に応じて Settings の **MCP Tools**（Allow）に `fetch_fetch/fetch` を登録して許可）とします。また、Terminal Sandbox が有効な環境では確認済みの版の固定（`git add`）がサンドボックス外実行となり承認プロンプトが出るため、Settings の **Terminal Commands**（Allow）に許可ルールを登録しておくとスムーズです（Linux / macOS では `command(git add)`、Windows シェルではプレフィックス一致が無効なため `command(regex:git add [A-Za-z0-9._/\\-]+)` のように `regex:` 形式で登録します）。
- **利用しない環境がある場合**: 文書の参照を保ち `validate` のリンク切れを防ぐため、全環境の配布ファイルは残したまま、`.harness/config/harness.local.toml` の `structure.environments` を利用する環境だけに縮小します（詳細は [ローカル設定のマージ規則](harness-overview.md#ローカル設定のマージ規則) を参照）。

### ナレッジ収集の「記録の促し」（Stop Hook）の調整

3 環境とも初期有効の `Stop` Hook により、一定ターンごと、または編集・エラー・サブエージェント・多数のツール呼出しなどの作業兆候があるターンに、summary 未更新のまま最大 3 回まで、エージェントへ経験知の記録（summary 作成・更新）を促す指示が自動送出されます。

- **頻度変更・実質停止**: [`.agents/skills/repository-memory/references/stop-nudge.json`](../../.agents/skills/repository-memory/references/stop-nudge.json) の値を 1 以上の整数で変更します（Hook は Stop のたびに読み直すため再起動不要）。`0` 以下を指定すると初期値に戻るため、実質的に促しを止めたい場合は極端に大きい整数を指定します。各キーの意味や挙動は [stop-nudge.md](../../.agents/skills/repository-memory/references/stop-nudge.md) を参照してください。※ このファイルはハーネス配布対象（`.harness/deployed.lock` 記録対象）のため、変更すると次回の再配備で衝突（`conflict`）になります。再配備時は差分を確認して調整値を引き継いでください。

## 導入先で Python 3.10 を使う場合

ハーネスは 3.11 以上では標準の `tomllib` を使いますが、Python 3.10 を使う場合は `tomli`（`1.1.0` 以上）が必要です。

### 依存確認と同期コマンドの分岐

```mermaid
flowchart TD
  Start["Python 3.10 で有効な tomli と uv.lock を確認"] --> CheckVer{"tomli の既存指定・lock 版"}
  CheckVer -->|"1.1.0 未満がロック済み"| Abort["製品側を無断変更せず未完として停止・報告"]
  CheckVer -->|"未指定または 3.10 条件不足"| AddTomli["uv add --dev で条件付き tomli を追加"]
  CheckVer -->|"1.1.0 以上がロック済み"| CheckDev{"dev グループまたは旧式 dev 依存あり"}
  AddTomli --> CheckDev
  CheckDev -->|"あり"| SyncDev["uv sync --group dev で同期"]
  CheckDev -->|"なし（本番 tomli が条件達成）"| SyncProd["uv sync（グループ指定なし）で本番依存を同期"]
  SyncDev --> Verify["import tomli と validate / check を実行"]
  SyncProd --> Verify
```

### 維持する原則と事前確認

- 製品の既存の `requires-python` とグループ設定を維持します（開発元の定義をコピーした場合は `>=3.10`）。
- 3.10 方式では、既存の `pyproject.toml` の有無や `.python-version` がコピー・keep・pending のどれになったかにかかわらず、`.python-version` を使用する 3.10 に合わせ、`uv` が実際に使う Python も 3.10 であることを確認します。製品とハーネスの環境を分け、ハーネス用に 3.10 を使う方法もあります。
- Python 3.10 で有効な `tomli` の既存指定と `uv.lock` のロック版を確認します。`1.1.0` 以上がロック済みなら重複追加せず、`1.1.0` 未満なら製品側を無断で変更せず未完として報告します。本番依存の既存指定は移動・削除しません。

### Step A: `tomli` の追加（未指定の場合のみ）

必要な指定がなければ配置先で条件付き開発依存を追加します。旧式の `tool.uv.dev-dependencies` がある場合を含め、追加先を `pyproject.toml` で確認してください。コマンドは Windows / Linux 共通です（`<配置先>` は配置先の絶対パス）。

```bash
uv --cache-dir <配置先>/uv.cache add --dev --offline --no-python-downloads "tomli>=1.1.0; python_version < '3.11'"
```

### Step B: 同期・import 確認・検査の実行

初回・再配備時と以降の同期・環境再作成時は、`dev` グループまたは旧式 dev 依存があれば配置先で `dev` を明示同期します。通常同期などで `dev` が外れた場合も検査前に同じ手順で復旧します（製品用途の同期設定は維持します）。

#### パターン 1: `dev` グループまたは旧式 `dev` 依存がある場合

**Windows（PowerShell）**

```powershell
uv --cache-dir <配置先>/uv.cache sync --locked --offline --no-python-downloads --group dev
<配置先>/.venv/Scripts/python.exe -c "import tomli"
<配置先>/.venv/Scripts/python.exe -X utf8 <配置先>/.harness/scripts/harness.py validate
<配置先>/.venv/Scripts/python.exe -X utf8 <配置先>/.harness/scripts/harness.py check
```

**Linux（Bash）**

```bash
uv --cache-dir <配置先>/uv.cache sync --locked --offline --no-python-downloads --group dev
<配置先>/.venv/bin/python -c "import tomli"
<配置先>/.venv/bin/python -X utf8 <配置先>/.harness/scripts/harness.py validate
<配置先>/.venv/bin/python -X utf8 <配置先>/.harness/scripts/harness.py check
```

#### パターン 2: 有効な既存の本番 `tomli` が条件を満たし、`dev` 依存が無い場合

最初の同期コマンドから `--group dev` を外して本番依存を同期し、続く `import tomli` と検査を実行します（本番依存は移動・削除しません）。

**Windows（PowerShell）**

```powershell
uv --cache-dir <配置先>/uv.cache sync --locked --offline --no-python-downloads
<配置先>/.venv/Scripts/python.exe -c "import tomli"
<配置先>/.venv/Scripts/python.exe -X utf8 <配置先>/.harness/scripts/harness.py validate
<配置先>/.venv/Scripts/python.exe -X utf8 <配置先>/.harness/scripts/harness.py check
```

**Linux（Bash）**

```bash
uv --cache-dir <配置先>/uv.cache sync --locked --offline --no-python-downloads
<配置先>/.venv/bin/python -c "import tomli"
<配置先>/.venv/bin/python -X utf8 <配置先>/.harness/scripts/harness.py validate
<配置先>/.venv/bin/python -X utf8 <配置先>/.harness/scripts/harness.py check
```

> [!CAUTION]
> **未完として停止する条件とバージョン保証**
>
> - 必要な Python やオフラインキャッシュがない場合、自動取得せず未完として止めてください。
> - `tomli` が `1.1.0` 未満でロックされている場合に製品側を無断で変更しないでください。依存準備や検査の失敗も未完として報告します。
> - 3.11 以上では標準の `tomllib` を使いますが、未試験の全バージョンを保証するものではありません。
