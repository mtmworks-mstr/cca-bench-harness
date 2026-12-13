# 検査の選択

変更に必要な検査だけを選ぶ手順である。委譲元エージェントが `verify` の指示文を作る前に行い、`verify` も選択の根拠を確かめるときに使う。具体的な値（パス・コマンド）は `.harness/config/harness.toml` が持ち、配備先ごとに違うので、この文書にはキーの名前だけを書く。

## 手順

検査を通常と異なる実行経路・権限で実行するとき、または実行経路や権限の違い（sandbox・通信・書込み権限・shell・外部 CLI・Hook）が結果に影響する失敗を調べるときは、先に [sandbox 検証と shell 操作](../../../../.repository-docs/operations/sandbox-verification.md) を読む。

1. `git status --porcelain --untracked-files=all` で、その作業の範囲の変更ファイルを列挙する。
2. `.harness/config/harness.toml` を読み、各ファイルを次のキーと照合する。
3. 当たったキーから、必要な検査を決める。

| 当たるキー | 必要な検査 |
|---|---|
| `[structure]` の `markdown_dirs` 配下、`required_files`、`skills`・`support_skills` の Skill フォルダ（`.agents/skills/<名前>/`） | `validate` |
| `[structure.<環境名>]` の `required_files`、`wrapper_skills`（`.claude/skills/<名前>/`） | `validate`（その環境のファイルだけなら `--env <環境名>`） |
| `[structure.shared_content]` の `files` | `validate` |
| `[[checks.commands]]` の各コマンドが読む範囲（コマンドの引数から分かる対象） | `check` |
| どのキーにも当たらない | 構造検査は不要 |

- 1つのファイルが複数のキーに当たるときは、当たった検査をすべて選ぶ。
- `[[checks.commands]]` の読む範囲がコマンドの引数から分からないときは、及ぶとみなして `check` を選ぶ。
- 実行コマンドの形は、リポジトリの uv の規定（ルートの `AGENTS.md`）と `harness.toml` の `[checks]` に従う。

## 指示文への書き方

選んだ検査と、当たったキーの名前を、`verify` の指示文の「完了条件」に書く（[呼び出し指示テンプレート](agent-instructions.md)）。どのキーにも当たらず検査を選ばない場合は、その旨と照合したキーも書く。

## 免除しない検査

この手順は、規定上必須の検査を免除しない。判断に迷う場合は、検査が及ぶものとみなして選ぶ。
