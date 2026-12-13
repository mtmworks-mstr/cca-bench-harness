# Claude Code CLI の呼出し例

親が Codex で、子が Claude Code の場合に、[ランナー](../scripts/dispatch.py) が組み立てる呼出しの構文例。手順は [SKILL.md](../SKILL.md) を参照する。構文は Claude Code CLI 2.1.207 のもの。[公式資料](https://code.claude.com/docs/en/headless) を確認する。既存の project 設定・権限・Hook を維持し、Hook を抑制しない（`--bare` は使わない）。

以下の子 CLI 構文は説明用であり、親が直接実行するコマンドではない。親は候補を明示選択し、`dispatch.py send --caller codex --candidate-id <選択した候補ID> ...` を使う。ランナーが再探索と保護を行い、選択された絶対パスを `CLAUDE_EXE` として使う。

新規テーマでは、本題を含まず実セッション ID・ログパス・cwd を尋ね、不明値は未確認と回答させる短い読み取り専用のプリフライトを使う（ログパスは補助で、生ログのバックアップは ID で探す。[実行記録の詳細](execution-records.md)）。CLI JSON の `session_id` と回答の ID、回答の cwd と呼出し時の Git ルートを照合し、次がすべて揃った場合だけ本題を送る。

- 終了コードが 0
- stdout 全体が JSON オブジェクトで、`is_error` が `false`（`subtype` があれば `success`）
- `session_id` が空でない文字列、`result` が文字列（プリフライトでは空でない）
- 回答の ID・cwd の照合が成立

非ゼロ終了、CLI のエラー結果、タイムアウト、中断では、識別情報が出力に残っていても本題を送らず報告する。ログパスだけ不明なら未確認のまま ID を保持し、必須としない。保存済みテーマはプリフライトを繰り返さず、その ID で再開する。`CHILD_ID` は照合済みの子 ID を表す。

~~~bash
"$CLAUDE_EXE" -p --output-format json --permission-mode plan < preflight.txt
"$CLAUDE_EXE" -p --output-format json --resume "$CHILD_ID" < prompt.txt
~~~

PowerShell 5.1 で非 ASCII stdin が変換されるのを避けるため、ランナーは Python から UTF-8 bytes を stdin に渡す。分岐の構文例は次のとおり。

~~~python
import subprocess
from pathlib import Path

root = Path.cwd()  # Git checkout root
child_exe = "<選択・保護済みの絶対パス>"
child_id = None  # 保存済みか、照合済みの子 ID。新規プリフライトでは None
if child_id is None:
    args = [child_exe, "-p", "--output-format", "json", "--permission-mode", "plan"]
    text = Path("preflight.txt").read_text(encoding="utf-8")
else:
    args = [child_exe, "-p", "--output-format", "json", "--resume", child_id]
    text = Path("prompt.txt").read_text(encoding="utf-8")
result = subprocess.run(args, input=text.encode("utf-8"), cwd=root,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
~~~

プリフライト後の初回本題と後続は同じ ID で再開し、再開のたびに出力の `session_id` を保存済み ID と照合する。本題の権限は既存設定のままで、権限の指定を足さない。例外は、ユーザーが単一ファイルの編集を明示的に許可した手動 request の当該送信だけで、親が原文と対象パスを照合して `--allow-edit` と `--edit-path` を組で渡したときに、ランナーがその送信にだけ `--allowedTools` を足す（下記）。再開に失敗したときは判別不能として停止し、再送も新規プリフライトもしない。親 ID は履歴案内の現在の ID を明示して渡す。


## 単一ファイルの編集許可（当該送信だけ）

`--allowedTools` は再開では復元されず、`-p --resume` は許可なしで始まるため、許可する送信ごとに渡す。ランナーは `--edit-path notes/plan.md` を `Edit(/notes/plan.md)` に変換する（先頭の `/` は Git ルート起点。`Write(path)` は一致しない）。この変換結果が、当該送信の実際の引数である。

~~~bash
"$CLAUDE_EXE" -p --output-format json --resume "$CHILD_ID" --allowedTools 'Edit(/notes/plan.md)' < prompt.txt
~~~

- 可変長オプションなので、引数の末尾に置く。空白・日本語を含むパスも1つの引数として渡す。
- 付けるのは当該送信だけで、プリフライト・自動返信・次の送信には付けない。
- 親からは `dispatch.py send --caller codex --candidate-id <選択した候補ID> ... --allow-edit "<許可の原文>" --edit-path notes/plan.md` と渡す。手順と入力規則、導入先が任意で置く拒否リスト `.agents/skills/agent-dispatch/edit-deny.json` は [SKILL.md](../SKILL.md) の「4a」を参照する。
