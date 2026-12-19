<!-- harness:begin id=gemini sha=069bb16e578efe632f6f0b5c2c7ddc34835debc1 -->

# Antigravity 固有の補足

- このセッションは Antigravity です。役割の起動は、各 Skill の `references/launch-antigravity.md` に従います。Codex 用の `launch-codex.md` と Claude Code 用の `launch-claude.md` は読みません。
- 役割の定義は [.agents/agents/](.agents/agents/) にあります。Skill は [.agents/skills/](.agents/skills/) の正本（`SKILL.md`）を直接参照して従います（ラッパーは使いません）。
- Antigravity で非対応の Hook・機能は、次の代替運用に従います。
  - `subagent-history` の代わりに、`invoke_subagent` が返す `conversationId` と `<appDataDir>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`（省略箇所のみ `transcript_full.jsonl`）を参照します。
  - `SubagentStart` Hook がないため、親が `.harness/state/memory/index.md` から関連知見を選んで子へ渡し、子は必要に応じて直接参照します。
  - `compact-plus` がないため、段階区切りでのセッション分割、手動の `/compact`、計画書や Artifact への外出しで文脈を維持します。
- `agent-dispatch` は Codex・Claude Code・Antigravity の 3 環境双方向に対応しています。Antigravity 親からの起動は `run_command` で `BypassSandbox: true` を指定し、Antigravity を子として起動する場合は既定が読取り専用で、`--allow-edit` 指定時のみワークスペース編集を許可します（`--edit-path` 非対応、詳細は [agent-dispatch](.agents/skills/agent-dispatch/SKILL.md)）。
- Antigravity の個人設定・ローカル状態は個人用です。共有経験知は [.harness/state/memory/](.harness/state/memory/README.md) で、`repository-memory` Skill の手順で扱います。
- [確認済みの版の固定](.harness/docs/conventions.md#確認済みの版の固定) で `git add <パス>` を実行するときは、`;` 等で他コマンドと連結せず単体コマンドで実行します。サンドボックス内で `.git/index.lock` の権限エラーが出た場合は、未ステージのまま完了にせず、単体の `git add <パス>` のみを `BypassSandbox: true` で再実行します。
<!-- harness:end id=gemini -->
<!-- 導入先の追加規定はこの下に記載します。 -->
