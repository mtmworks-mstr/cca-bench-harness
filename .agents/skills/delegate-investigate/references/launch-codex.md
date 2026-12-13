# Codex での起動手順

実行環境が Codex のときに、[SKILL.md](../SKILL.md) の「委譲元エージェントによる呼び出しと評価」で従う。

- 起動時は `fork_turns="none"` を指定する。
- 起動ツールで [investigate.toml](../../../../.codex/agents/investigate.toml) の `investigate` 役割を指定する。
- 外部調査の起動時は、ユーザー指定の URL があればそのまま渡し、問い、範囲、比較観点、完了条件を子に伝える。[investigate.toml](../../../../.codex/agents/investigate.toml) の取得と報告の手順に従うよう指示し、根拠付きの要約と、代替手段を使った場合の理由・結果を完了報告で確かめる。
- 代替手段の `web.open`：検索スニペットは本文ではない。[根拠規約](../../../../.repository-docs/evidence-policy.md#統合時の照合) に従い、引用・節・URL を示す。要約しか取れず本文の引用がない報告は、同じ節の照会・修正依頼に従って扱う。
- 報告の採否は[根拠規約](../../../../.repository-docs/evidence-policy.md#統合時の照合)に従い、親は既定では原文を取り直さない。親が Fetch MCP で原文 URL の対象の節を取得するのは、ユーザーの指摘に対する再評価、またはユーザーが原文の直接確認を明示したときだけで、確認できなければ `未確認` とする。
- 同じ子への再開（照会・修正依頼）：完了した担当の `agent_id` を `collaboration.followup_task` の `target`、追加依頼を `message` に指定して再開する。`agent_id` は [サブエージェント履歴](../../../../.repository-docs/operations/subagent-history.md) の `list --session-id '<現在ID>'` で探す。`record_id` は show 用であり再依頼先ではない。
