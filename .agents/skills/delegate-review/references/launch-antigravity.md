# Antigravity での起動手順

実行環境が Antigravity のときに、[SKILL.md](../SKILL.md) の「委譲元エージェントによる呼び出しと評価」で従う。

- `invoke_subagent` で `TypeName` に `review`、`Model` に既定で `"flash"` を指定して起動する（ユーザーが別モデルを明示した場合を除く）。定義は [.agents/agents/review.md](../../../../.agents/agents/review.md)。
- 子は親の会話履歴を継承しないため、[呼び出し指示テンプレート](agent-instructions.md) の5項目を単独で読める形で渡す。Antigravity には `SubagentStart` Hook がないため、親が `.harness/state/memory/index.md` から関連知見を選んで渡す。
- `tools` から `edit_file`・`write_file`・`invoke_subagent` を除外しているが、`run_command` を許可しているためコマンド経由の書込み経路は完全には防げない。起動指示の「実行してはいけない作業」に編集禁止（`run_command` は読取り専用コマンド限定）と追加委譲禁止を明記し、この制約を報告に含める。
- 完了報告に不明点・矛盾・根拠不足があり報告だけでは判断できない場合は、`invoke_subagent` が返した `conversationId` に対応する `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略された行のみ `transcript_full.jsonl`）を確認する。
- 同じ子への再開（指摘反映後の再確認等）：完了した担当には `send_message` に `conversationId` を指定して文脈を保ったまま続けられる。続きの依頼にも「実行してはいけない作業」に編集禁止を書く。
- [確認済みの版の固定](../../../../.harness/docs/conventions.md#確認済みの版の固定) で `git add <パス>` を実行するときは、`;` 等で他コマンドと連結せず単体コマンドで実行する。サンドボックス内で `.git/index.lock` の権限エラーが出た場合は、未ステージのまま完了にせず、単体の `git add <パス>` のみを `BypassSandbox: true` で再実行する。
