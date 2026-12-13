# Antigravity での起動手順

実行環境が Antigravity のときに、[SKILL.md](../SKILL.md) の「委譲元エージェントによる呼び出しと評価」で従う。

- `invoke_subagent` で `TypeName` に `verify`、`Model` に既定で `"flash"` を指定して起動する（ユーザーが別モデルを明示した場合を除く）。定義は [.agents/agents/verify.md](../../../../.agents/agents/verify.md)。
- 子は親の会話履歴を継承しないため、[呼び出し指示テンプレート](agent-instructions.md) の5項目を単独で読める形で渡す。Antigravity には `SubagentStart` Hook がないため、親が `.repository-state/memory/index.md` から関連知見を選んで渡す。
- 書込みを Git 管理外の検査ログに限る制限はツール設定だけでは保証できない（`invoke_subagent` のみ除外し、`edit_file`・`write_file`・`run_command` は許可しているため）。起動指示の「許可する作業」「実行してはいけない作業」に Git 管理対象への変更禁止・書込み先限定・追加委譲禁止を明記し、保証できない旨を報告に含める。
- 完了報告に不明点・矛盾・根拠不足があり報告だけでは判断できない場合は、`invoke_subagent` が返した `conversationId` に対応する `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略された行のみ `transcript_full.jsonl`）を確認する。
- 同じ子への再開・状態管理：完了した担当には `send_message` に `conversationId` を指定して文脈を保ったまま続けられ、必要に応じて `manage_subagents`（`list` / `kill`）で状態管理する。コマンドがバックグラウンドに移った場合は終了を待ってから報告するよう指示する。
