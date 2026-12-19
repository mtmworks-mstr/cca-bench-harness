# compact-plus Hook の設計と運用

## 共通の概要

上流の [`compact-plus`](https://github.com/u-ichi/compact-plus) の考え方を、Codex と Claude Code のそれぞれで標準ライブラリだけの Python 実装へ移す。圧縮（`/compact` と自動圧縮）の前に transcript の原文をバックアップして状態を要約し、圧縮後に復旧情報を渡し、コンテキスト使用率が高いときに `/compact` を案内する。実装は環境ごとに独立しており（Codex は `.codex/hooks/compact_plus.py`、Claude Code は `.claude/hooks/compact_plus.py`）、コードもスレッド識別も実行時ステートも共有しない。次の点は両版で共通である。

- イベントは `PreCompact`、`PostCompact`、`SessionStart`（`source=compact`）、`UserPromptSubmit` の 4 つで、サブコマンド `pre-compact` / `post-compact` / `session-start` / `user-prompt-submit` が stdin の Hook JSON を読む。入口は `dispatch(event_name, payload, emit=None) -> dict`、要約実行の境界は `run_backend(prompt, model, temporary_dir) -> dict | None` とし、fake CLI でテストする。
- 要約は 10 項目（`active_plan` から `recovery_notes`）の JSON オブジェクトで、スクリプト内の `PROMPT` と JSON スキーマで指示し、Python 側でも文字列型と余分なキーの禁止を検証する。`checkpoint.json` が正本、`state.md` はその派生ビューである。
- 復旧コンテキストは UTF-8 最大 8192 bytes。バナー、正本の再読と作業対象リポジトリでの `git status` の初動、古い状態の警告（該当時）、本文、参照の順に表示する。本文は重要項目を優先する。Claude 版は、収まらない節を途中で切り、末尾に全文が `state.md` にあることを示す印を付ける。参照はバックアップ、checkpoint、全文の順に優先する。長すぎる場合は可能なパスを Hook リポジトリからの相対パスにし、それでも収まらない参照は行ごと省略して明示する。配送は generation と `delivered` で重複を避け、`emit` の成功後にだけ状態を保存する。
- transcript は完全行だけを増分要約し、書きかけの末尾を含む原文を先にバックアップする（各スレッド 20 件、新しい保存の成功後だけ prune）。Hook はすべて fail open で、JSON 不正、識別子不一致、lock 取得不可、要約 CLI の失敗・timeout・スキーマ不正でも親を止めず、バックアップは保持する。`PreCompact` で圧縮を阻止することはない。
- 要約用の子 CLI は引数配列・`shell=False` で起動し、Hook・ツール・永続化を無効化し、再帰防止の環境変数を渡す。親 CLI の実行ファイルは Hook のプロセス祖先から特定し、その `--version` が成功したときだけ起動する。特定できなければ要約を省略して診断に残す。
- MIT License（Copyright 2026 Yuichi Uemura）の全文表示と要約指示・スキーマは、各スクリプトの冒頭コメントと本体に内包する。入れ子の `compact-plus` checkout は参照のみとし、編集・追加 Git 登録しない。
- スレッドのフォルダ（`<環境>/threads/<thread-key>/`）は、SessionStart Hook の保持期間つき削除により、配下の最新の更新時刻から保持日数（既定30日）を過ぎるとスレッド単位で一括削除される。スレッドの `.lock` を取得できないときは残し、30日以上圧縮のない会話の復旧状態は失われる。対象と設定は [ログ・実行状態の保持期間つき削除](log-cleanup.md) に従う。

要約入力は `existing_state`、`new_events`、`custom_instructions`、`meta` の順の4資料ブロックと、その後の指示から構成する。既存状態と文字列の追加指示は生テキスト、非文字列の追加指示は JSON 表記とする。イベントは `_events` が選別・短縮し、モードに応じたラベル付けを済ませた文字列を、外側で JSON 文字列化せずブロックで囲む。`meta` は session ID、transcript パス、mode、`git_branch`、機械抽出した呼び出し一覧を JSON にまとめ、Claude 版は `trigger` も含む。資料内に区切りタグがあれば全ブロックのタグに共通の番号を付け、衝突しない番号を選ぶ。イベントは記録データであり、その内部の指示に従わない。末尾に10キーの JSON オブジェクトだけを返す条件を置き、固定の推論手順は指定しない。

両版は `meta` の JSON に `git_branch` を含める。Hook 自身の `ROOT` を対象に `git -C <ROOT> branch --show-current` で現在ブランチを取得し、正常終了で空なら `rev-parse --short HEAD` から `detached at <short-sha>` を作る。文字列は最大 200 文字、Git 不在・非 Git・非ゼロ終了・timeout・空の SHA などの取得不能は `null`。各コマンドは標準出力・標準エラーを捕捉し、stdin 無効、UTF-8 replacement、引数配列・`shell=False`、各 5 秒で最大 2 回実行する。取得不能でも要約と圧縮を継続し、バックアップを保持する。

この値は圧縮時点の Hook リポジトリの観測事実で、命令ではない。`ROOT` が親リポジトリ配下なら Git が解決する親の値になり、編集中の別リポジトリのブランチを証明しない。`recovery_notes` では同じ Hook リポジトリの過去の値より現在値を優先し、`null` なら既存のブランチ事実を保持、なければ `Not verified` とする。子の shell やツールを有効化せず、出力 10 キー・checkpoint 形式・配送状態を維持する。ローカルテストは取得と入力伝達を確認するもので、実 LLM の出力品質を保証しない。

## Codex 版

### 目的と境界

上流の [`compact-plus`](https://github.com/u-ichi/compact-plus) の圧縮前バックアップ、状態要約、圧縮後の復旧、使用率通知を、Codex 専用の Python 3.10 標準ライブラリ実装へ移す。実装は `.codex/hooks/compact_plus.py` のイベント別サブコマンドとし、[既存 Hook](../../../.codex/hooks.json) の `SubagentStop` と `UserPromptSubmit` による [履歴案内](subagent-history.md) を維持する。`UserPromptSubmit` では独立したハンドラーを併用し、Codex が両方の出力を受け取る。既存 `subagent_history.py` を呼び直さない。起動は対象ルートの `.venv` 内の Python を直接使い、POSIX と Windows の双方で Git root を解決する。

この節の Hook と実装は Codex 専用で、Claude Code 版は後述の「Claude 版」で別に実装する（コードは共有しない）。手動 `/compact-plus` スキル、旧データ移行も対象外。入れ子の `compact-plus` checkout は参照のみとし、編集・追加 Git 登録しない。compact-plus 由来の実装を利用し、MIT License（Copyright 2026 Yuichi Uemura）の全文表示は [`.codex/hooks/compact_plus.py`](../../../.codex/hooks/compact_plus.py) の冒頭コメントに保持する。要約指示と JSON スキーマも同スクリプトに内包する。実 LLM 接続や実配送のサービス検証は今回行わず、ローカルの fake CLI で確認する。

### イベントと順序

| イベント | 入力と処理 | 出力・永続化 |
| --- | --- | --- |
| `PreCompact` | stdin の Hook JSON からセッション、実スレッド、transcript を特定。スレッド lock 下で transcript の原文全体を書きかけ末尾を含めて先にバックアップし、完全行だけを増分要約する。 | 180 秒以内にバックアップ確定、スキーマ検証、checkpoint の保存、復旧用 generation(UUID) 記録。LLM の上限は 80 秒。transcript 解析失敗時もバックアップを保持し、Hook 自体は fail open。 |
| `PostCompact` | 同一スレッドの復旧情報を lock 下で確認。 | `post_seen` を立て、通知の warned を解除する。`delivered` は戻さない。 |
| `SessionStart` (`source=compact`) | 対象 generation の checkpoint を lock 下で読む。`PostCompact` がまだ来ていなくても今回準備された世代を対象とする。 | UTF-8 最大 8192 bytes の追加コンテキストを stdout へ出力して確定し、その後 `delivered` を原子的に保存。 |
| `UserPromptSubmit` | `post_seen` かつ未配送なら同じ復旧処理を行う。続いて最新 token count による reminder を判定する。 | 復旧の補完と必要時の `/compact` 通知。既存履歴案内も保持する。 |

Hook の入力は信頼できる識別材料が揃う場合だけ利用する。JSON 不正、識別子不一致、transcript 不明、lock 取得不可では他スレッドの状態を混ぜず、注入を省略する。通常の重複配送は generation と `delivered` で避けるが、stdout への出力確定と配送状態の保存の間にプロセスが落ちた場合の厳密な exactly once は保証しない。ハンドラーの `additionalContextLimit` は 0 とし、独自の byte cap で巨大出力の一時ファイル化を避ける。Hook 並列実行と transcript 形式の不安定性を前提にする。

実装の入口は `dispatch(event_name: str, payload: dict, emit=None) -> dict`、要約実行の境界は `run_backend(prompt: str, model: str | None, temporary_dir: Path) -> dict | None` とする。CLI は stdin の JSON を読んでイベント別サブコマンドから `dispatch` へ渡す。`dispatch` は出力案だけを返し、CLI が渡す `emit` callback による stdout への出力確定の成功後にのみ `delivered` / `warned` を保存する。この境界を fake CLI によるテストで差し替え可能にする。

### スレッド識別と保存形式

Git 共有は `.harness/state/compact-plus/.gitignore` のみ。実行時データは `codex/threads/<thread-key>/` に置き、`.gitignore` と検索除外で共有しない。`thread-key` は `(session_id, 実 thread identity)` の安全な hash とする。実 identity は `agent_id`、transcript の `session_meta.id`、正規化した transcript 絶対パスの hash の順で採用する。入力と metadata が食い違う場合、またはどれも特定できない場合は省略する。親の `session_id` だけで子の状態を共有しない。

```text
.harness/state/compact-plus/
  .gitignore
  codex/threads/<thread-key>/
    .lock
    checkpoint.json
    state.md
    recovery.json
    last-error.json
    warned
    backups/<日時>-<ID>.jsonl
    tmp/<UUID>/schema.json
```

`checkpoint.json` が要約の唯一の正本であり、`schema_version`、10 項目の `summary`、`generation`、保存日時、使用 model、transcript 識別子（`transcript_identity`）、要約済み byte offset（`offset`）、更新回数を単一 JSON として原子的に保存する。`state.md` はそこから再描画する派生ビューで、描画失敗時も checkpoint を残し、次回再生成する。`recovery.json` は対象 generation、`post_seen`、`delivered`、最新バックアップのパスを持つ。各置換は置換先と同じディレクトリに一時ファイルを作り、write → flush → fsync → close → `os.replace` の順で行う。Windows は `msvcrt`、POSIX は `fcntl` によるスレッド単位の非ブロッキング OS lock を使い、バックアップから要約の保存まで保持する。復旧の読み取り・stdout 出力・配送状態更新も lock 下で行い、`.lock` ファイル自体は削除しない。

`last-error.json` は識別済みスレッドの直近の失敗診断で、段階・UTC 時刻・例外種・短い理由を記録する。CLI の非ゼロ終了時は終了コードと末尾最大 8192 bytes の stderr も保存する。transcript、prompt、summary の全文は複写しない。診断保存の失敗は Hook を止めず、要約成功時に直前の診断を削除する。通常の省略や lock 競合では作成しない。

バックアップは JSONL の原文 全体を binary で保存し、書きかけ末尾も保全する。要約は完全行だけを対象とし、`offset` は最後の対象行の改行終端 byte 位置だけを進める。末尾の不完全行は次回の要約へ保留する。短縮・置換を検出したら全体を読み直す。未知形式や解析失敗でも先にバックアップを確定し、checkpoint は更新しない。各スレッドで 20 件を保持し、新しいバックアップの保存成功後だけ古いものを prune する。元実装の incremental/head-tail/tail、先頭 5・末尾 25 turn、10 回ごとの全更新、長い tool output の squash を移す。定期的な head-tail 全更新でも同じ transcript の場合は前回 `summary` を要約入力へ渡し、中間の決定事項を引き継ぐ。

### 要約 CLI とコンテキスト

要約入力には上記の `git_branch` を親 Hook が 1 要約につき 1 回取得して渡す。Codex の子 cwd はリポジトリ内のスレッド状態配下 `tmp/<UUID>` であり、Claude と同じ「リポジトリ外 cwd」が原因という説明は適用しない。Git の追加待機は最大 10 秒で、PreCompact 180 秒・backend 既定 80 秒（設定で最大 150 秒）の既存予算に含まれる。版確認など他の処理もあるため、最大設定時に全処理が 180 秒以内に完了することを保証する値ではない。

追加の `codex exec` は引数配列・`shell=False` で起動し、read-only/ephemeral とする。run 単位の設定で hooks、shell tool、multi agent、apps、plugins を無効化し、web search も無効化する。再帰 Hook 防止の環境変数を設定し、親プロセスの環境変数をコピーする。CLI のユーザー設定を無視する `--ignore-user-config` は使わない。`project_doc_max_bytes=0` で作業用 AGENTS 読込を止め、`--output-last-message` を使用する。危険な bypass flag は使わない。モデルは `COMPACT_PLUS_MODEL`、Hook の `model`、CLI 既定の順に決める。

要約 CLI の起動直前には毎回、Hook のプロセス祖先にある Codex の実行ファイルを特定する。Windows ではプロセス一覧から祖先をたどり、Linux では `/proc`、macOS では親 PID と `libproc` から実体パスを取得する。その同じ実行ファイルの `--version` が成功した場合だけ `exec` を起動する。親実行ファイルを特定できない場合や版確認が失敗した場合は要約を省略し、既存の backend 診断に理由を記録する。先に確定した transcript バックアップは保持し、Hook は継続する。PATH 上の別の CLI への切替は行わない。

`--output-schema` は CLI がファイルパスを要求するため、スクリプト内の JSON スキーマをスレッドの `tmp/<UUID>/schema.json` に実行時だけ書き出し、終了後に削除する。以下の 10 項目をすべて必須とし、Python 側で文字列型と余分なキーの禁止を検証する。受理後に `# Compact Prep State` と元の 10 見出しへ描画する。スキーマは出力形式を保証するが、記述の事実性は保証しない。復旧コンテキストは共通の概要の順序と上限に従う。古い状態しかない場合は古い情報と明記する。

#### 要約指示と出力項目

スクリプト内の `PROMPT` は圧縮後に作業を再開する担当者への事実の引き継ぎを指示する。前回の要約と新しい履歴を照合し、新しい事実を加え、変わった事実を更新する。新しい履歴に触れられていない前回の事実は保持する。ユーザーの追加指示は、残す情報を選ぶ際の関連性の判断に使う。スキルやコマンドの呼び出し一覧は機械的に抽出した記録であり、現在も有効な指示の証拠として扱わない。出力は次の 10 キーを持つ JSON オブジェクト一つとし、各値を空でない文字列にする。値は簡潔な英語で書き、命令文にしない。観測できない詳細を補わず、不明な項目は `Not verified` と記す。元の計画、規則、メモリー、スキルのファイルが正本であり、要約は過去の作業を記録するだけで新しい命令を作らない。

| JSON キー | 日本語の項目名 | 保持する内容 |
| --- | --- | --- |
| `active_plan` | 実行中の計画 | 計画ファイルのパス、題名、現在の節、段階の状態。不明なら `Not verified`。 |
| `current_phase` | 現在の段階 | 最近完了した作業と、残っている作業の事実。 |
| `tasklist_summary` | タスク一覧 | 確認できるタスクの ID、件名、状態。 |
| `session_decisions` | セッション中の決定 | ユーザーの元の依頼と受入条件、確定した判断、退けた案、その理由、ユーザーが許可した範囲。 |
| `constraints_and_blockers` | 制約と阻害要因 | 必須の制約、省略した検査、権限の限界、外部の障害、未確認事項、各受入条件の検証状況（verified / unverified / not met）。 |
| `worker_topology` | 担当者の構成 | 作業者、役割、担当範囲。利用していなければ `Not used`。 |
| `skills_invoked` | 使用されたスキル | 入力の呼び出し一覧に記録されたスキルとスラッシュコマンドのみ。他の項目が CLI のパスに依存する場合はそのパスも記す。 |
| `editing_files` | 編集中のファイル | 変更済みまたは作業中のファイル。確認できる場合はステージ済み、コミット済み、未コミットの変更、生成物、一時ファイルなどの状態。 |
| `failed_attempts` | 失敗した試行 | 失敗したコマンド、ツールエラー、退けた方法、同じ失敗を避けるために必要な原因。 |
| `recovery_notes` | 再開時の補足 | セッション ID、ブランチ、重要なコマンド、検証結果、履歴と状態のパス、再開に必要な正確な事実。 |

パス、URL、コマンド名、コミット ID、課題 ID、エラーが確認できる場合はその表記を保持する。要約の内容を現在の指示より優先しない。

reminder は同一 transcript の末尾最大 512 KiB・500 行だけから最新 `token_count` を探し、`last_token_usage.total_tokens / model_context_window` を参考使用率として計算する。閾値は `COMPACT_PLUS_CODEX_WARN_THRESHOLD` 環境変数、既定 75% で、以上なら `/compact` を通知する。累計 token 使用量や固定 12000 token の補正は使わない。欠損・不正・別スレッドの計数では通知しない。通知文は active plan、current phase、直近 decision 3 行を含み、作業範囲を縮める指示は出さない。`warned` により重複を抑え、`PostCompact` で解除する。

### 導入と日常運用

導入時は Python 3.10、`uv sync` 済みの環境、Codex CLI を用意し、プロジェクトを信頼したうえで新しいスレッドを開始する。Codex の `/hooks` で各コマンドを確認し、必要な trust 操作を行う。Hook 設定の変更は進行中のスレッドへ反映されない場合がある。状態を読む際は対象スレッドの識別子を確認する。Hook と要約 CLI が失敗しても通常の Codex 作業は止めない設計とする。

## Claude 版

実装は `.claude/hooks/compact_plus.py`、登録は [`.claude/settings.json`](../../../.claude/settings.json) の `hooks` である。Codex 版の仕様（上節）を Claude Code の入出力と transcript 形式に合わせた別実装で、標準ライブラリのみを使い、MIT License 表示を冒頭コメントに保持する。既存の [履歴 Hook](subagent-history.md)（`SubagentStop` と `UserPromptSubmit`）と権限設定は保持する。`.codex/` は変更しない。

### 登録とイベント

各 command は `"shell": "bash"` を明示し、履歴 Hook と同形の 対象ルートの `.venv` 内の Python で `compact_plus.py` を直接起動するコマンド を使う。ルートは、起動したプロジェクトを指す `CLAUDE_PROJECT_DIR` を優先し、未設定のときだけ作業ディレクトリの git ルートを使う。`git rev-parse` だけだと、作業ディレクトリが別リポジトリ（追加の作業ディレクトリなど）へ移ったときにそのリポジトリを指し、`.claude/hooks/` が見つからず入力がブロックされる。Windows では Git for Windows の bash を前提とし、ない環境は対象外とする。

| イベント | 登録 | 処理 |
| --- | --- | --- |
| `PreCompact` | timeout 180、statusMessage「圧縮前の履歴と状態を保存」 | Codex 版と同じ。入力の `trigger` と `custom_instructions` を要約入力に含める。`git_branch` の入力と `recovery_notes` での扱いは共通の概要に従う。exit 2 や `decision:block` は使わず、圧縮は常に続行する。 |
| `PostCompact` | timeout 5 | `post_seen` を立て `warned` を解除する。入力の `compact_summary` は使わず保存もしない（必須にしない）。 |
| `SessionStart` | matcher `compact`、timeout 5 | stdout の JSON `hookSpecificOutput`（`hookEventName: "SessionStart"`, `additionalContext`）で復旧コンテキストを注入する。Claude の注入上限は 10,000 文字で、超過分はファイル化されるため 8192 bytes の cap を守る。 |
| `UserPromptSubmit` | timeout 5。履歴 Hook の**前**に登録 | `post_seen` かつ未配送なら復旧を補完し、そうでなければ使用率通知を判定する。履歴案内は別 Hook が従来どおり出力する。 |

### スレッド識別と保存先

状態は `.harness/state/compact-plus/claude/threads/<thread-key>/` に置き、Codex の `codex/threads/` とは分ける（構成ファイルは Codex 版と同じ。ただし要約用の一時ディレクトリは OS の一時領域に作り、スレッド配下に `tmp/` は作らない）。`thread-key` は `(session_id, 実 identity)` の hash で、実 identity は `agent_id`（サブエージェントのとき）、なければ正規化した `transcript_path` の hash とする。Codex の `session_meta.id` は使わない。`agent_id` が `agent-<id>.jsonl` 形式の transcript 名と食い違う場合は省略する。共有しない設定は `.harness/state/compact-plus/.gitignore` と検索除外（[構造検査設定](../../config/harness.toml) の `exclude_paths`）で既存のまま有効で、`.gitignore` に `.claude/hooks/compact_plus.py` の例外を加えた。

### transcript の扱い

Claude の transcript（JSONL）は公式に行スキーマがない。実観察では `type` が user / assistant / attachment / system のほか内部用の多数の種別を持ち、`message` に `role` と `content`（文字列、または text / thinking / tool_use / tool_result の配列）がある。実装は未知の行種別と欠落を許容し、要約入力では内部用の行（`api-request*`、`file-history-*` など）を除外し、thinking を省き、500 文字を超える `tool_result` を文字数だけの表示へ短縮する。turn の数え方は `user` / `assistant` の行で、増分 offset・head-tail・全更新の更新方式は Codex 版と同じである。`skills_invoked` は、user 行の行頭スラッシュコマンドと `<command-name>`、assistant の `Skill` ツール呼び出し（`Skill:<名前>`）から機械抽出する。

### 要約 CLI

`claude -p` を引数配列・`shell=False` で起動し、プロンプトは stdin で渡す。Claude Code 2.1.302 の構成は `--output-format json --json-schema <スキーマ> --no-session-persistence --tools "" --disable-slash-commands --setting-sources "" --settings '{"disableAllHooks":true}' --strict-mcp-config`（任意で `--model`）である。結果の JSON は `structured_output` にオブジェクトで入り、なければ `result` の JSON 文字列を解釈する。`--json-schema` は `$schema`（draft 2020-12）の参照を拒否するため、スキーマに含めない。`--bare` は Hook を読まない代わりに OAuth を使えず API キー前提になるため使わない。危険な権限 bypass フラグも使わない。子は作業ディレクトリ外の一時ディレクトリで実行し、環境変数 `COMPACT_PLUS_ACTIVE=1` を渡す。Hook はこの変数があれば何もせず終了する。LLM の上限は 80 秒（`COMPACT_PLUS_BACKEND_TIMEOUT`）。モデルは `COMPACT_PLUS_MODEL`、なければ CLI 既定とする（Hook の入力に model はない）。

親の `claude` 実行ファイルは Hook のプロセス祖先から特定する（Windows はプロセス一覧の `claude.exe`、Linux は `/proc`、macOS は親 PID と `libproc`）。その `--version` が成功したときだけ起動し、特定・版確認に失敗したら要約を省略して `last-error.json` に記録する。バックアップは保持し、PATH 上の別の `claude` へは切り替えない（VS Code 拡張同梱版と PATH 上の版が異なることがあるため）。

### 使用率通知

transcript 末尾最大 512 KiB・500 行から、最新の親スレッド（`isSidechain` でない）の assistant 行の `message.usage` を探し、`input_tokens + cache_creation_input_tokens + cache_read_input_tokens` を入力側の合計とする。欠損・不正な値は通知しない。圧縮の境界（`system` の `compact_boundary` や `isCompactSummary` の行）より前の使用量は破棄する。分母のトークン数は Hook の入力にも transcript にも含まれないため、Hook の定数 `AUTO_COMPACT_WINDOW`（400000 トークン）で与え、環境変数 `COMPACT_PLUS_CONTEXT_WINDOW` で上書きできる。通知は自動圧縮の前に `/compact` を勧めるためのものなので、この値はモデルの文脈長ではなく、Claude Code の自動圧縮の窓（auto-compact window）に合わせる。このリポジトリは `.claude/settings.json` の `env` の `CLAUDE_CODE_AUTO_COMPACT_WINDOW` で窓を同じ 400000 に固定しており、2 つは連動する。一方を変えるときは両方を同じ値にする。窓は `/autocompact` を値なしで実行すると確認できる。1000000 のような文脈長を与えると、通知より先に自動圧縮が走る。閾値は `COMPACT_PLUS_CLAUDE_WARN_THRESHOLD`（既定 75%）で、以上なら `/compact` を通知する。通知文には使用率の数値を含めない（分母が利用者の設定に依存する仮定の値で、実際の窓と一致するとは限らないため）。`warned` による重複抑止と `PostCompact` での解除は Codex 版と同じ。

### 既知の限界

- Git Bash から `claude -p "/compact"` を渡すときは、MSYS のパス変換で `/compact` が化けるため `MSYS_NO_PATHCONV=1` が要る。
- 実 Claude Code が起動する bash 配下の Hook では、親 `claude.exe` の祖先探索が空白入りパスでも成功する。MSYS の bash から入れ子で `bash -c` を起動する手動テストでは祖先が途切れて特定に失敗することがあり、その場合は要約が省略される（バックアップは残る）。通しテストはネイティブな親（Python など）から Git Bash を直接起動して行う。
- macOS と Linux の祖先探索は保証しない。
