<!-- harness:begin id=claude sha=ba6c073880787bfa51a22ebf2cab7a7d5e3579c6 -->
@AGENTS.md

# Claude Code 固有の補足

- このセッションは Claude Code です。役割の起動は、各 Skill の `references/launch-claude.md` に従います。Codex 用の `launch-codex.md` は読みません。
- 役割の定義は [.claude/agents/](.claude/agents/) にあります。Skill は [.claude/skills/](.claude/skills/) の薄いラッパーで登録されています。ラッパーには手順がなく、正本の `.agents/skills/<名前>/SKILL.md` を Read ツールで読んで従います。
- 追加の作業ディレクトリ（別リポジトリ）を調べるときは `cd` せず、絶対パスか `git -C <パス>` を使います。シェルの作業ディレクトリが残ると、Hook や git の結果がそのリポジトリを指します。
- Claude の auto memory（`~/.claude/projects/` 配下）は個人用です。共有経験知は [.repository-state/memory/](.repository-state/memory/README.md) で、`repository-memory` Skill の手順で扱います。
<!-- harness:end id=claude -->
<!-- 導入先の追加規定はこの下に記載します。 -->
