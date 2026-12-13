<!-- harness:begin id=gemini sha=d0b798d68ad8e209361b2100fa4359ac379d0988 -->

# Antigravity 固有の補足

- このセッションは Antigravity です。役割の起動は、各 Skill の `references/launch-antigravity.md` に従います。Codex 用の `launch-codex.md` と Claude Code 用の `launch-claude.md` は読みません。
- 役割の定義は [.agents/agents/](.agents/agents/) にあります。Skill は [.agents/skills/](.agents/skills/) の正本（`SKILL.md`）を直接参照して従います（ラッパーは使いません）。
- Antigravity で非対応の Hook・機能は、次の代替運用に従います。
  - `subagent-history` の代わりに、`invoke_subagent` が返す `conversationId` と `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略箇所のみ `transcript_full.jsonl`）を参照します。
  - `SubagentStart` Hook がないため、親が `.repository-state/memory/index.md` から関連知見を選んで子へ渡し、子は必要に応じて直接参照します。
  - `compact-plus` がないため、段階区切りでのセッション分割、手動の `/compact`、計画書や Artifact への外出しで文脈を維持します。
  - `agent-dispatch` は Antigravity 移植の対象外とします。
- Antigravity の個人設定・ローカル状態は個人用です。共有経験知は [.repository-state/memory/](.repository-state/memory/README.md) で、`repository-memory` Skill の手順で扱います。
<!-- harness:end id=gemini -->
<!-- 導入先の追加規定はこの下に記載します。 -->
