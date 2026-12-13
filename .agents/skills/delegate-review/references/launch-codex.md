# Codex での起動手順

実行環境が Codex のときに、[SKILL.md](../SKILL.md) の「委譲元エージェントによる呼び出しと評価」で従う。

- 起動時は `fork_turns="none"` を指定する。
- 起動ツールで [review.toml](../../../../.codex/agents/review.toml) の `review` 役割を指定する。
- 同じ子への再開（照会・修正依頼）：完了した担当の `agent_id` を `collaboration.followup_task` の `target`、追加依頼を `message` に指定して再開する。`agent_id` は [サブエージェント履歴](../../../../.repository-docs/operations/subagent-history.md) の `list --session-id '<現在ID>'` で探す。`record_id` は show 用であり再依頼先ではない。続きの依頼にも、「実行してはいけない作業」に編集禁止を書く。
