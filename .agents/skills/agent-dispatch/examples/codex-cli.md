# Codex CLI の呼出し例

親が Claude Code で、子が Codex の場合に、[ランナー](../scripts/dispatch.py) が組み立てる呼出しの構文例。手順は [SKILL.md](../SKILL.md) を参照する。構文は Codex CLI 0.169.0 のもの。[公式資料](https://learn.chatgpt.com/docs/non-interactive-mode.md) を確認する。既存の project 設定・権限・Hook を維持し、Hook を抑制しない。

以下の子 CLI 構文は説明用であり、親が直接実行するコマンドではない。親は候補を明示選択し、`dispatch.py send --caller claude --candidate-id <選択した候補ID> ...` を使う。ランナーが再探索と保護を行い、選択された絶対パスを `CODEX_EXE` として使う。

新規テーマでは、本題を含まず実セッション ID・ログパス・cwd を尋ね、不明値は未確認と回答させる短い読み取り専用のプリフライトを使う（ログパスは補助で、生ログのバックアップは ID で探す。[実行記録の詳細](execution-records.md)）。JSONL の `thread.started` の `thread_id` と回答の ID、回答の cwd と呼出し時の Git ルートを照合し、次がすべて揃った場合だけ本題を送る。

- 終了コードが 0
- JSONL の全行が解析でき、`turn.completed` があり、`turn.failed` と `error` がない
- `--output-last-message` のファイルがあり、プリフライトでは空でない
- プリフライトでは `thread.started` が1件だけある
- 回答の ID・cwd の照合が成立

非ゼロ終了、CLI のエラー、完了欠損、タイムアウト、中断では、識別情報が出力に残っていても本題を送らず報告する。ログパスだけ不明なら未確認のまま ID を保持し、必須としない。保存済みテーマはプリフライトを繰り返さず、その ID で再開する。`CHILD_ID` は照合済みの子 ID、`LAST_MESSAGE` は実行ごとの専用一時ファイルのパスを表す。

~~~bash
"$CODEX_EXE" exec --sandbox read-only --json --output-last-message "$LAST_MESSAGE" - < preflight.txt
"$CODEX_EXE" exec --sandbox read-only resume --json --output-last-message "$LAST_MESSAGE" "$CHILD_ID" - < prompt.txt
~~~

PowerShell 5.1 で非 ASCII stdin が変換されるのを避けるため、ランナーは Python から UTF-8 bytes を stdin に渡す。分岐の構文例は次のとおり。

~~~python
import subprocess
from pathlib import Path

root = Path.cwd()  # Git checkout root
child_exe = "<選択・保護済みの絶対パス>"
child_id = None  # 保存済みか、照合済みの子 ID。新規プリフライトでは None
last_message = "temporary-last-message.txt"  # 実装では実行ごとの専用一時ファイル
if child_id is None:
    args = [child_exe, "exec", "--sandbox", "read-only", "--json",
            "--output-last-message", last_message, "-"]
    text = Path("preflight.txt").read_text(encoding="utf-8")
else:
    args = [child_exe, "exec", "--sandbox", "read-only", "resume", "--json", "--output-last-message",
            last_message, child_id, "-"]
    text = Path("prompt.txt").read_text(encoding="utf-8")
result = subprocess.run(args, input=text.encode("utf-8"), cwd=root,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
~~~

`--sandbox read-only` を既定として毎回明示し、ユーザーがチャットで子による編集を明示的に許可した依頼だけ `--sandbox workspace-write` に替える（既存設定を広げる唯一の例外。許可の原文は履歴に残す）。構文は `codex exec --sandbox workspace-write resume` のように `exec` の直後、`resume` の前へ指定する。プリフライト後の初回本題と後続は同じ ID で再開し、再開出力の `thread.started` の `thread_id` を保存済み ID と照合する。`thread.started` がなければ、その回の ID は未確認として結果を返し、自動返信はしない。再開に失敗したときは判別不能として停止し、再送も新規プリフライトもしない。親 ID は履歴案内の現在の ID を明示して渡す。

## 接続できないときのワークアラウンド

プリフライトで子の回答の session_id が「未確認」になって終了コード 3 で止まるなど、Codex の子へ接続できないときは、版の更新と再起動の両方を行う。

1. 選択した CLI の版を確認し、必要に応じて更新する。`detect` は CLI の版を確認しない。
2. Codex のバックグラウンドサーバーを再起動する。
3. `detect` で候補を再探索し、ユーザーに選択を求める。送り直すのは、ユーザーが指示したときに、新しいテーマキーで新しい子セッションを始める場合だけである（[SKILL.md](../SKILL.md) の「5. 結果の扱い」）。失敗したテーマへの自動の再送はしない。
