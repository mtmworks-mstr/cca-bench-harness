# Antigravity での起動手順

実行環境が Antigravity のときに、[SKILL.md](../SKILL.md) の「委譲元エージェントによる呼び出しと評価」で従う。

- `invoke_subagent` で `TypeName` に `investigate`、`Model` に既定で `"flash"` を指定して起動する（ユーザーが別モデルを明示した場合を除く）。定義は [.agents/agents/investigate.md](../../../../.agents/agents/investigate.md)。
- 子は親の会話履歴を継承しないため、[呼び出し指示テンプレート](agent-instructions.md) の5項目を単独で読める形で渡す。Antigravity には `SubagentStart` Hook がないため、親が `.repository-state/memory/index.md` から関連知見を選んで渡す。
- `tools` から `edit_file`・`write_file`・`invoke_subagent` を除外しているが、`run_command` を許可しているためコマンド経由の書込み経路は完全には防げない。起動指示の「実行してはいけない作業」に編集禁止（`run_command` は読取り専用コマンド限定）と追加委譲禁止を明記し、この制約を報告に含める。
- 外部調査では、`investigate` は `.agents/plugins/fetch/` の Fetch MCP（`call_mcp_tool`：`ServerName: "fetch_fetch"`, `ToolName: "fetch"`）で一次資料の原文を取得し、途中で切り詰められた場合は `start_index` で継続する。`search_web` の要約だけで断定・完了とせず、報告では取得手段と原文か要約かを書く。Fetch MCP が利用できない・起動エラーになる場合は、理由と確認できなかった範囲を報告する。採否は [根拠規約](../../../../.repository-docs/evidence-policy.md#統合時の照合) に従う。
- 完了報告に不明点・矛盾・根拠不足があり報告だけでは判断できない場合は、`invoke_subagent` が返した `conversationId` に対応する `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略された行のみ `transcript_full.jsonl`）を確認する。
- 同じ子への再開：`send_message` に `conversationId` を指定して再開できる（再開時も「実行してはいけない作業」に編集禁止を書く）。
