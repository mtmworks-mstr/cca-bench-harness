# Antigravity での起動手順

実行環境が Antigravity のときに、[SKILL.md](../SKILL.md) の「委譲元エージェントによる呼び出しと評価」で従う。

- `invoke_subagent` で `TypeName` に `implement`、`Model` に既定で `"flash"` を指定して起動する（ユーザーが別モデルを明示した場合を除く）。定義は [.agents/agents/implement.md](../../../../.agents/agents/implement.md)。
- 子は親の会話履歴を継承しないため、[呼び出し指示テンプレート](agent-instructions.md) の5項目を単独で読める形で渡す。Antigravity には `SubagentStart` Hook がないため、親が `.repository-state/memory/index.md` から関連知見を選んで渡す。
- `tools` から `invoke_subagent` を除外して追加の委譲を防いでいる。それ以外のツール制限は設けず、変更範囲は起動指示の「許可する作業」で所有ファイルを限定し、「実行してはいけない作業」に追加委譲禁止と担当外書込み禁止を明記する。
- 完了報告に不明点・矛盾・根拠不足があり報告だけでは判断できない場合は、`invoke_subagent` が返した `conversationId` に対応する `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略された行のみ `transcript_full.jsonl`）を確認する。
- 同じ子への再開：`send_message` に `conversationId` を指定して文脈を保ったまま続けられる。
