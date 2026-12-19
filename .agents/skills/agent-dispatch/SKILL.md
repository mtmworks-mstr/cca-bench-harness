---
name: agent-dispatch
description: Codex・Claude Code・Antigravity の親から別の CLI のメインエージェントへ直接依頼し、テーマごとに同じ子セッションを継続するときに使う。
---

# 異種 CLI への依頼

ユーザーと対話している親（Codex・Claude Code・Antigravity）が、異なる種類の CLI のメインエージェント（子）へ依頼し、同じテーマの回答を同じ子セッションで追跡する。同種の CLI への依頼、子からの再委譲は対象外とする。

親が自分でコマンドツールからランナー [scripts/dispatch.py](scripts/dispatch.py) を直接起動する。プリフライト・本題・再開・返信と履歴の記録はランナーが行うので、サブエージェント（investigate など）に起動や記録を任せない。既存の Hook・権限設定は変えず、`--bare` など Hook を抑制する指定もしない。

引数と stdin の構成は [Claude Code の呼出し例](examples/claude-code-cli.md)、[Codex の呼出し例](examples/codex-cli.md)、[Antigravity の呼出し例](examples/antigravity-cli.md) を参照する。

## 手順

作業ディレクトリを対象リポジトリのルートにし、準備済みの `.venv` の Python を相対パスで直接起動する。以下は Windows（`./.venv/Scripts/python.exe`）のコマンド例であり、Linux などの POSIX 環境では Python を `./.venv/bin/python` に置き換える。`.codex/rules/agent-dispatch.rules` と Python・スクリプトのパス表記および `send --caller` までの引数順を一致させる。`--caller` の値と後続の引数はこの Rules では限定しない。`detect` はこの Rules による特別な許可の対象外であり、通常の実行条件に従う。

### 1. 依頼先の確認

`detect` で親と異なる種類の CLI の候補を探す。`codex`・`claude` が親のときは `--target` を省略するともう一方（`claude`・`codex`）が選ばれ、Antigravity を選ぶときは `--target antigravity` を明示する。`antigravity` が親のときは `--target`（`codex` または `claude`）の指定が必須である。同種の指定は断る。候補が1件でも、親は以下の選択を毎回ユーザーに求める。指定された CLI の種類だけでは実行ファイルの選択にならない。

```text
./.venv/Scripts/python.exe -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py detect --caller <codex|claude|antigravity> [--target <codex|claude|antigravity>]
```

`targets` の各候補について、絶対 `path`、`sources`（由来）、`recommended`（推奨）、`running`（実行中なら `true`、それ以外は未確認）、候補自身の拡張機能版 `extension_version`、`version_status`（`latest` / `older` / `unknown`）、`prerelease`、同じ拡張機能グループの全版 `extensions` を示す。`errors` も探索診断として伝える。候補は実行せずに列挙されるため、拡張機能版は CLI 自体の版ではなく、CLI の版と互換性は選択前には未確認である。`recommended` は判断の補助であり、同じ拡張機能グループで実行中のパスが分かればそれを優先する。実行中の候補がない場合は比較可能な安定版を優先するので、最新版のプレリリースと推奨が異なることがある。実行中と確認できなくても停止中とは限らない。見つからなければ依頼できないと報告する。

利用可能なら選択ツールを使い、なければ番号付き一覧をチャットに示す。例えば「1: パス A（由来・推奨・版と確認状況）、2: パス B（同）、3: 再探索、4: キャンセル。番号を選んでください」。実際の一覧では全候補の完全なパスと上記の情報を省略せず、再探索とキャンセルを必ず選べるようにする。無回答、曖昧な回答、再探索前の古い番号では進めない。再探索後は新しい一覧を提示して選び直す。キャンセルなら送信しない。選択は今回の依頼ごとであり、恒久的な既定にはしない。

候補には PATH、既知のユーザー領域（`~/.gemini/bin` 等を含む）、IDE 拡張機能、実行中プロセスのほか、Git 管理外の `.harness/state/skills/agent-dispatch/agents.json` と `AGENT_DISPATCH_CODEX` / `AGENT_DISPATCH_CLAUDE` / `AGENT_DISPATCH_ANTIGRAVITY` / `ANTIGRAVITY_AGENTAPI_EXE` の絶対パスを追加できる。設定例は `{"codex":{"executable":"<絶対パス>"},"claude":{"executable":"<絶対パス>"},"antigravity":{"executable":"<絶対パス>"}}`。実パスや設定ファイルを共有・コミットしない。設定や発見は信頼性・互換性の保証ではない。選択後、ランナーは候補 ID を再探索し、一致する実体の保護と版・必要な CLI 機能を検証する。Windows では実行ファイルと経路をハンドルで保護し、POSIX では所有者・書込み権限を検査する（信頼した所有者による同時変更は保証外）。保護できないスクリプトや `.cmd` などは表示されても起動しない。

### 2. 親 ID とテーマキー

- 親 ID は、UserPromptSubmit の履歴案内が示す現在の `session_id` を `--parent-id` に渡す。案内が届いていない場合に限り、環境変数（`CODEX_THREAD_ID`、`CLAUDE_CODE_SESSION_ID`、`ANTIGRAVITY_CONVERSATION_ID`）が現在の ID だと分かるときだけ `--parent-id-from-env` を使う。取得できなければ起動しない。
- テーマキーは `[a-z0-9][a-z0-9-]{0,63}`、親 ID は `[A-Za-z0-9-]{1,128}` の値だけを受け付ける。同じテーマの継続には同じテーマキーを使い、別の話題には新しいテーマキーを使う。
- 会話履歴はテーマごとに Git 管理外の `.harness/state/skills/agent-dispatch/YYYY/MM/<親ID>/<依頼先>/<テーマキー>.md` に保存する。`<依頼先>` は子の CLI（`claude`・`codex`・`antigravity`）で、YYYY/MM は親 ID の最初の送信月に固定する。月が変わっても同じ親の既存・新規テーマをその月に置く。この履歴は CLI 本来のセッションログ（正本）とは別物で、生ログの内容は書き込まない。
- 子の生ログは、ターンの成功と履歴の保存の後に、子 ID で見つけた正本の最新1本を同じ依頼先フォルダの `backups/<子ID>.jsonl` に保存する（Git 管理外）。安全に特定できなければ保存せず旧バックアップを保持し、理由は結果の `notes` に出る。バックアップの成否は送信結果・終了コード・再送禁止に影響しない。探索の規則、保存の条件、`notes` の文言は[実行記録の詳細](examples/execution-records.md)を参照する。
- 旧配置の履歴は読み書き・移行・削除しない。旧テーマの続きでも、新しいテーマとして新しい子（新セッション）から始まる。

### 3. 依頼文の作成

[委譲指示の5項目](../delegate-implement/references/agent-instructions.md)（期待するゴール、許可する作業、実行してはいけない作業、必要なコンテキスト、完了条件）を `## 見出し` で具体化する。子は会話履歴を持たないので、参照資料はパスと該当箇所を示し、足りない情報は本文に含める。初回の依頼文に5項目の見出しがないと、ランナーは送信しない。

ランナーは依頼文の末尾に共通事項を足す。サブエージェントの起動・再委譲・agent-dispatch の使用をしないこと、最終回答に実セッション ID とログパス（不明なら「未確認」）を書くこと。Claude Code への依頼には、実行時間の上限（`--timeout` の秒数）と、上限内に終わらない見込みならそこまでの結果と残りの作業を回答することも足す。ログパスは補助情報である。バックアップは回答のパスではなく ID で正本を探す。

### 4. 送信

親が Codex の場合、初回・再開・手動の後続・自動返信のすべての `send` は、コマンド実行ツールに `sandbox_permissions: "require_escalated"` と `justification` を指定して実行する。親が Antigravity の場合、初回・再開・手動の後続・自動返信のすべての `send`（および保護対象の実行ファイル・プロセス情報へのアクセスを要する実行）は、コマンド実行ツールに `BypassSandbox: true` を指定して実行する。また、Windows の Antigravity ではプレフィックス一致の Allow ルールが無効であり通常の Allow ルールは完全一致のみ有効なため、自動承認を設定する場合は `command(regex:...)` 形式の Allow ルールを使う（[Antigravity の呼出し例](examples/antigravity-cli.md)）。これらはいずれもランナーを sandbox 外で起動するためのツール設定であり、ランナーや子 CLI のコマンドライン引数には加えない。子 CLI の権限指定は下記の規定に従う。

```text
./.venv/Scripts/python.exe -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py send --caller <codex|claude|antigravity> [--target <codex|claude|antigravity>] --candidate-id <選択した候補ID> --topic <テーマキー> --parent-id <親ID> --request-file <依頼文ファイル>
```

`antigravity` が親のとき、および `codex`・`claude` が親で `antigravity` を呼び出すときは `--target` を明示する。

- `--candidate-id` は選択した `targets` の `id` をそのまま渡す。各起動直前にも再探索し、同じ ID と実体の保護を確認する。消失・差替え・保護や互換性の確認失敗では送信せず、再探索して選び直す。プリフライト後、本題直前の差替えは `main_not_sent` として扱う。選択済み CLI の版・ヘルプ確認は本題の送信前に実行される。
- 依頼文は、Git 管理外の `.harness/state/skills/agent-dispatch/requests/`（無ければ作る）に UTF-8 の一時ファイルとして置いて `--request-file` で渡し、送信が成功したら削除する（失敗して送り直す間は残してよい）。送信内容は履歴に残るので、依頼文のファイルは残さない（取り残しは SessionStart Hook が1日後に自動削除する。履歴は親 ID のフォルダ単位で最終更新から既定30日後に削除する。[削除の仕様](../../../.harness/docs/operations/log-cleanup.md)）。状態フォルダの直下や `requests/` 以外には置かない。標準入力（`--request-file -`）は、日本語が置換されない経路（bash のヒアドキュメントなど）に限って使う。
- 新規テーマは、本題を含まない読み取り専用のプリフライトで子の実 ID・ログパス・作業ディレクトリを回答させる。子は自分の ID をコマンドで確認しないと答えられない場合があるため、プリフライトの文面は、確認に必要な読み取り専用のコマンドの実行を許す（調査を禁じると Codex は ID を「未確認」と答えて停止する）。CLI 出力の ID と回答の ID、回答の作業ディレクトリと呼出し時の Git ルートが一致したときだけ、同じ ID を再開して本題を送る。ログパスだけ確認できなくても、照合済みの ID は保持する（ログパスは補助で、必須ではない）。
- 保存済みのテーマは、プリフライトをやり直さず保存済みの ID で再開する。再開のたびに CLI 出力の ID を保存済みの ID と照合する。
- 同じ親 ID への送信はテーマにかかわらず直列化される。先行送信が長く、`--lock-timeout`（既定 60 秒）の待機で終了コード 2・未送信となった場合は、先行送信の完了後にやり直す。
- 履歴を保存できない、または入力が正規表現に合わない場合は、依頼を送信せず終了コード 2 で返す。記録の不整合などによる拒否は「5. 結果の扱い」に従う。
- 権限は既存設定のまま使い、狭める方向だけを既定とする。プリフライトは Claude に `--permission-mode plan`、Codex に `--sandbox read-only`、Antigravity に `--input-format stream-json --output-format stream-json --settings <settings-file> --mode plan` を付ける。Codex の本題と後続も `--sandbox read-only` を既定とし、ユーザーがチャットで子による編集を明示的に許可した依頼（手動 `--kind request`）だけ、その発言の原文を `--allow-edit` に渡して `--sandbox workspace-write` にする。Claude の本題と後続は既存設定のままで、例外は次の単一ファイルの編集許可だけである。Antigravity の全ターンで `--input-format stream-json --output-format stream-json --settings <settings-file>`（`agentMode: ""`、`toolPermission: "request-review"`）、再開時は `--resume <ID>` を付ける。Antigravity の既定（プリフライト・本題・許可なし後続）は `permissions.deny: ["write_file(*)", "command(*)"]` で読取り専用とし、ユーザーがチャットで子による編集を明示的に許可した依頼の手動 `--kind request` に限り、その発言の原文を `--allow-edit` に渡すことで `write_file(*)` の `deny` を外してワークスペース内ファイル編集を許可する（`command(*)` は引き続き拒否）。Codex と Antigravity ともに `--allow-edit` による許可の原文は履歴に残り、`--kind auto` での `--allow-edit` は拒否され、次回の許可なし再開には継承されない。`--edit-path` は Claude Code 専用のため、Codex と Antigravity の子で指定するとランナーが子を起動する前に終了コード 2 で拒否する。

### 4a. Claude Code の子へ単一ファイルの編集を許可する

子が Claude Code（親が Codex または Antigravity）で、ユーザーがチャットで単一ファイルの編集を明示的に許可したときだけ使う。Claude 子は再開すると書込みが承認されないため、許可した回の手動 `--kind request`（新規テーマの本題、または既存テーマの手動後続）に限り、次の2つを必ず組で渡す。

```text
... send --caller <codex|antigravity> [--target claude] --candidate-id <選択した候補ID> ... --allow-edit "<ユーザーが許可した発言の原文>" --edit-path <Git ルートからの相対パス>
```

- 親は、原文が対象ファイルを個別に許可しているかを自分で照合してから渡す。ランナーは許可の有無を推論せず、パスから許可を推測しない。範囲が曖昧なら編集を許可せず、ユーザーに確認する。
- ランナーはその送信の Claude にだけ `--allowedTools 'Edit(/<相対パス>)'` を付ける。履歴には送信前に、許可の原文・権限指定・実際の引数（`実行引数`。実行ファイルは `claude` / `codex` / `agy`、Codex の一時ファイルは `<last-message-file>`、Antigravity の一時設定ファイルは `<settings-file>` に置換）を保存する。プリフライト、自動返信（`--kind auto`。付けると拒否する）、次回以降の送信には付かず、前回の許可は継承されない。続けて編集させるときは、毎回ユーザーの許可を確認して付ける。既存の deny・ask・Hook・設定は上書きしない。
- 渡せるのは1回につき1ファイルだけ。次はランナーが子を起動する前に終了コード 2 で拒否する。`--allow-edit` と `--edit-path` の片方だけ・重複・空値、Git ルートの外・絶対パス・ドライブ・UNC・バックスラッシュ・空/`.`/`..` の構成要素、文字・数・半角空白・`.`・`-`・`_`、および文字・数・結合文字に続く結合文字以外の文字（ワイルドカード、括弧、引用符、カンマ、コロン、制御文字、先頭や空白・記号の直後の結合文字や異体字セレクタなどの不可視文字を含む）、Windows の予約デバイス名（`NUL`、`CON`、`COM1` など。拡張子を除いて判定し、OS を問わず拒否する）、ディレクトリや特殊ファイル、親ディレクトリのない新規ファイル、Git ルートから対象までの symlink・junction。対象は既存の通常ファイル、または親ディレクトリが既にある新規ファイルである。新規ファイルを指定すると、同名のパスの配下への書込みが許可されるか分からないので、依頼文で配下への書込みを禁止し、結果を確認する。
- 導入先は、編集を許可してはならないパスを `.agents/skills/agent-dispatch/edit-deny.json`（任意）に書ける。配布元には置かず、コミットもしない。無ければ拒否なしとして扱う。書式は次のとおり。項目は Git ルートからの相対パスで、`/` で終わればフォルダ（配下すべて）、それ以外はファイルの完全一致とし、glob は使わない。各項目には `--edit-path` と同じ規則（`/` で終わる印だけ追加で許す）を当て、既存のディレクトリを `/` なしで書くと不正になる。照合は OS を問わず、Unicode を NFC にそろえたうえで大文字・小文字を区別しない（Edit 規則と存在確認には元の綴りをそのまま使う）。一覧が読めない・JSON として壊れている・`schema_version` や型が違う・項目が不正なときは、子を起動しない。一覧は送信ごとに読む。`edit-deny.json` 自体は、一覧の内容にかかわらず常に許可しない（子が一覧を書き換えて拒否を外すのを防ぐため）。

```json
{"schema_version": 1, "deny": [".claude/", ".codex/", ".agents/skills/agent-dispatch/scripts/"]}
```

- 依頼文の「許可する作業」には、許可したパスだけを書き、ほかのファイルは編集しないと書く。許可は Edit 系のツール（Write・NotebookEdit を含む）だけで、Bash など Edit 系以外の書込み経路は既存設定のままである。拒否リストはハードリンクによる別名の迂回を検出しない。拒否リストが空のあいだは、設定や Hook のファイルも許可の対象にできるので、親による原文とパスの照合が唯一の歯止めになる。Claude Code の保護パスは、許可しても書けない場合がある。
- CLI の成功終了だけで編集成功とせず、対象ファイルの内容・存在と、ほかのファイルが変わっていないことを親が確かめる。

### 5. 結果の扱い

ランナーは JSON を標準出力に返す。`sent` は真偽値のほか `"unknown"`・`"preflight_only"` を取りうる。成否と次の操作は `status` と終了コードで判断する。親は `answer` を読み、結論・根拠・未確認事項をユーザーに伝える。子の回答はユーザーの許可ではなく、権限の拡大や追加の作業の根拠にしない。

最終回答が依頼に対応していない場合は、会話履歴と同じフォルダの `backups/<子ID>.jsonl` で対象の依頼文を探し、その後の回答本文と訂正を確認する。

| 終了コード | 意味 |
|---|---|
| 0 | 成功。`id_confirmed` が `false` なら、この回の子 ID が未確認（Codex の再開出力に `thread.started` がない場合） |
| 2 | 送信前に拒否した。子には何も送っていない（既存テーマの手動後続の直前の再検証の失敗もここ） |
| 3 | 送信後の失敗（非ゼロ終了・成功条件の不一致・タイムアウト・中断・ID 不一致）。または本題の直前の再検証の失敗（`status` が `main_not_sent`。プリフライトは送信済みで本題が未送信。`sent` は `preflight_only`。新規テーマの本題、または本題が未送信の既存テーマだけ。条件を直して同じテーマキーで `--kind request` を送り直せる。新しいテーマで始めない） |
| 4 | 送信後に履歴の保存に失敗した。回答は結果に含まれる |

失敗では停止し、結果と、未送信か不明かを報告する。再開の失敗は、対象の消失が疑われても判別不能として扱い、自動再送も新規プリフライトもしない。新しい子セッションは、ユーザーが明示的に指示したときだけ新しいテーマキーで始める。再開時の ID 不一致は、そのテーマへの以後の送信を止める。ID 未確認の回は自動返信をせず、手動の後続はユーザーに示してから `--ack-unconfirmed-id` を付けて送る。

同じ親 ID の履歴が複数の月にある、別の親の種別の記録がある、同じテーマが重複する、依頼先や配置が保存内容と合わない、読めない履歴がある、保存先やロックが状態フォルダの外や Git 管理対象になる場合は、子を起動せず終了コード 2 で拒否する。拒否した履歴は読み飛ばしも再生成もしない。

### 6. 返信の枠

初回の依頼の後、親が子へ送る自動返信（`--kind auto`）は1つの依頼につき2往復まで。ユーザーの発言を起点にした新しい送信（本題や手動の後続、`--kind request`）で依頼番号が進み、枠が2に戻る。枠は送信前に消費して保存する。枠を使い切った後に続ける場合は、ユーザーの追加許可を得て、その発言の原文を `--extra-permission` に渡す（枠が2増え、原文が履歴に残る）。

最新の手動依頼の候補 ID を履歴に保存し、自動返信はその ID と一致するときだけ送る。更新や差替えで ID が変わった場合、保留中の自動返信は破棄して新しい手動依頼を待つ。ID が記録されていない旧履歴も自動返信できず、ユーザーの新しい手動依頼で選び直して再開する。自動返信のために履歴の ID を上書きしない。
