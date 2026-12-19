# Antigravity CLI の呼出し例

親が Codex または Claude Code で、子が Antigravity（`agy`）の場合に、[ランナー](../scripts/dispatch.py) が組み立てる呼出しの構文例、および Antigravity が親になる場合の呼出し例を示す。手順は [SKILL.md](../SKILL.md) を参照する。既存の project 設定・権限・Hook を維持し、Hook を抑制しない。

以下の子 CLI 構文は説明用であり、親が直接実行するコマンドではない。親は候補を明示選択し、`dispatch.py send --caller <codex|claude> --target antigravity --candidate-id <選択した候補ID> ...` を使う（`codex`・`claude` が親のときは `--target` 省略時にもう一方の CLI が選ばれるため、Antigravity を呼ぶ場合は `--target antigravity` を明示する）。ランナーが再探索と保護を行い、選択された絶対パスを `AGY_EXE` として使う。

## Antigravity が子の場合

新規テーマでは、本題を含まず実セッション ID・ログパス・cwd を尋ね、不明値は未確認と回答させる短い読み取り専用のプリフライトを使う（ログパスは補助で、生ログのバックアップは ID で探す。[実行記録の詳細](execution-records.md)）。NDJSON の `result.conversation_id`（および `init` イベントの `conversation_id`）と回答の `session_id`、回答の `cwd` と呼出し時の Git ルートを照合し、次がすべて揃った場合だけ本題を送る。

- 終了コードが 0
- stdout の非空行がすべて JSON オブジェクトとして解析でき、`event == "result"` のイベントと `result` オブジェクトがある
- `result.status` が `"SUCCESS"`
- `result.conversation_id` が `[A-Za-z0-9-]{1,128}` に一致し、`init` イベントの `conversation_id` がある場合はすべてと一致する
- `result.response` が空でない文字列
- 回答の `session_id`・`cwd` の照合が成立

非ゼロ終了、CLI のエラー結果、タイムアウト、中断では、識別情報が出力に残っていても本題を送らず報告する。ログパスだけ不明なら未確認のまま ID を保持し、必須としない。保存済みテーマはプリフライトを繰り返さず、その ID で再開する。`CHILD_ID` は照合済みの子 ID、`SETTINGS_FILE` は実行ごとの一時設定ファイルのパスを表す。

~~~bash
"$AGY_EXE" --input-format stream-json --output-format stream-json --settings "$SETTINGS_FILE" --mode plan < preflight-stream.jsonl
"$AGY_EXE" --input-format stream-json --output-format stream-json --settings "$SETTINGS_FILE" --resume "$CHILD_ID" < prompt-stream.jsonl
~~~

- 全ターンで `--input-format stream-json --output-format stream-json --settings <settings-file>` を付け、プリフライト時は `--mode plan`、再開時は `--resume <CHILD_ID>` を付ける。
- 一時設定ファイル（`agy-settings.json`）には、既定（プリフライト・本題・許可なし後続）では `write_file(*)` と `command(*)` を両方拒否する読取り専用設定を書き出す。手動 `--kind request` で `--allow-edit` を指定した当該ターンに限り、`write_file(*)` の `deny` を外してワークスペース内ファイル編集を許可する（`command(*)` は引き続き拒否）。

既定（読取り専用）：

~~~json
{"agentMode": "", "toolPermission": "request-review", "permissions": {"deny": ["write_file(*)", "command(*)"]}}
~~~

手動 `--kind request` で `--allow-edit` を指定した当該ターン：

~~~json
{"agentMode": "", "toolPermission": "request-review", "permissions": {"deny": ["command(*)"]}}
~~~

- `stream-json` の標準入力は、1 行の NDJSON として `{"event": "user", "message": {"content": "<プロンプト>"}}` に末尾改行を付け、UTF-8 bytes で渡す。Windows の PowerShell 5.1 で非 ASCII stdin が変換されるのを避けるため、また Windows・Linux 双方で同じように動作させるため、ランナーは Python の `subprocess.run(..., input=...)` で直接 UTF-8 bytes を渡す。分岐の構文例は次のとおり。

~~~python
import json
import subprocess
from pathlib import Path

root = Path.cwd()  # Git checkout root
child_exe = "<選択・保護済みの絶対パス>"
child_id = None  # 保存済みか、照合済みの子 ID。新規プリフライトでは None
allow_edit = False  # 手動 --kind request で --allow-edit を指定した当該ターンだけ True
deny_rules = ["command(*)"] if allow_edit else ["write_file(*)", "command(*)"]
settings_file = Path("agy-settings.json")  # 実装では実行ごとの一時ディレクトリ内
settings_file.write_text(
    json.dumps(
        {
            "agentMode": "",
            "toolPermission": "request-review",
            "permissions": {"deny": deny_rules},
        },
        ensure_ascii=False,
    ),
    encoding="utf-8",
)
args = [
    child_exe,
    "--input-format", "stream-json",
    "--output-format", "stream-json",
    "--settings", str(settings_file),
]
if child_id is None:
    args += ["--mode", "plan"]
    text = Path("preflight.txt").read_text(encoding="utf-8")
else:
    args += ["--resume", child_id]
    text = Path("prompt.txt").read_text(encoding="utf-8")
payload = (json.dumps({"event": "user", "message": {"content": text}}, ensure_ascii=False) + "\n").encode("utf-8")
result = subprocess.run(args, input=payload, cwd=root,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
~~~

- 会話履歴の `実行引数`（`history_argv`）には、実行ファイルの絶対パスを `agy` に、一時設定ファイルのパスを `<settings-file>` に置換して残す。

~~~json
["agy", "--input-format", "stream-json", "--output-format", "stream-json", "--settings", "<settings-file>", "--mode", "plan"]
["agy", "--input-format", "stream-json", "--output-format", "stream-json", "--settings", "<settings-file>", "--resume", "<CHILD_ID>"]
~~~

- 既定（プリフライト・本題・許可なし後続）は `permissions.deny: ["write_file(*)", "command(*)"]` で読取り専用とする。ユーザーがチャットで子による編集を明示的に許可した依頼の手動 `--kind request` に限り、`--allow-edit "<ユーザーが許可した発言の原文>"` を渡すことで当該ターンの `write_file(*)` の `deny` を外してワークスペース内ファイル編集を許可する（`command(*)` は引き続き拒否）。許可の原文は履歴に残り、自動返信（`--kind auto` で `--allow-edit` を指定すると終了コード 2 で拒否）および次回の許可なし再開には継承されない。`--edit-path` は Claude Code 専用のため非対応であり、Antigravity の子で指定するとランナーが子を起動する前に終了コード 2 で拒否する。

~~~text
# 編集を許可する手動依頼の呼出し例（Windows）
./.venv/Scripts/python.exe -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py send --caller <codex|claude> --target antigravity --candidate-id <選択した候補ID> --topic <テーマキー> --parent-id <親ID> --kind request --allow-edit "<ユーザーが許可した発言の原文>" --request-file <依頼文ファイル>

# 編集を許可する手動依頼の呼出し例（Linux）
./.venv/bin/python -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py send --caller <codex|claude> --target antigravity --candidate-id <選択した候補ID> --topic <テーマキー> --parent-id <親ID> --kind request --allow-edit "<ユーザーが許可した発言の原文>" --request-file <依頼文ファイル>
~~~

- プリフライト後の初回本題と後続は同じ ID で再開し、再開のたびに `result.conversation_id` を保存済み ID と照合する。再開に失敗したときは判別不能として停止し、再送も新規プリフライトもしない。

## Antigravity が親の場合の呼出し例

Antigravity が親になるときは `--caller antigravity` とし、`--target` に `codex` または `claude` を必ず指定する。親 ID は履歴案内が示す現在の `session_id` を `--parent-id` で渡し、案内がない場合に限り現在の ID と分かっている環境変数 `ANTIGRAVITY_CONVERSATION_ID` を `--parent-id-from-env` で参照する。

Windows では `./.venv/Scripts/python.exe`、Linux では `./.venv/bin/python` を使う。

~~~text
# Windows（PowerShell 等）
./.venv/Scripts/python.exe -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py detect --caller antigravity --target <codex|claude>
./.venv/Scripts/python.exe -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py send --caller antigravity --target <codex|claude> --candidate-id <選択した候補ID> --topic <テーマキー> --parent-id <親ID> --request-file <依頼文ファイル>

# Linux（POSIX シェル）
./.venv/bin/python -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py detect --caller antigravity --target <codex|claude>
./.venv/bin/python -X utf8 ./.agents/skills/agent-dispatch/scripts/dispatch.py send --caller antigravity --target <codex|claude> --candidate-id <選択した候補ID> --topic <テーマキー> --parent-id <親ID> --request-file <依頼文ファイル>
~~~

- `--parent-id-from-env` を使う場合は、`--parent-id <親ID>` の代わりに `--parent-id-from-env` を指定する（併用不可）。
- 親が Antigravity の場合、実行ファイルの保護ハンドル・プロセス列挙・状態フォルダへの書込みがサンドボックスの制約を受けるため、`send`（および必要な `detect`）はコマンド実行ツールで `BypassSandbox: true` を指定して実行する。
- Windows の Antigravity では Windows シェルでプレフィックス一致の Allow ルールが無効であり、通常の Allow ルールは完全一致のみ有効となる。引数（`--target`・`--candidate-id`・`--topic`・`--parent-id` 等）が都度変わる `dispatch.py` 呼出しを自動承認するには、`command(regex:...)` 形式の Allow ルールを使う。

~~~text
# Windows の Allow ルール例
command(regex:\./\.venv/Scripts/python\.exe -X utf8 \./\.agents/skills/agent-dispatch/scripts/dispatch\.py send --caller antigravity .*)

# Linux の Allow ルール例
command(regex:\./\.venv/bin/python -X utf8 \./\.agents/skills/agent-dispatch/scripts/dispatch\.py send --caller antigravity .*)
~~~

- 権限を絞る場合は、`send` だけを許可する、または `--target` 等を固定した正規表現にするなど、運用に合わせて範囲を限定する。
