# 実行記録の詳細

運用手順と拒否時の対応は [agent-dispatch](../SKILL.md) を参照する。

- 会話履歴の front matter は子の ID・ログパス・最新の手動依頼の候補 ID・依頼番号・返信枠を持つ。候補 ID のない旧履歴は手動依頼で再開するまで自動返信できない。本文はターンごとの権限指定・実行引数・送信内容と最終回答を時系列で記す。
- Claude Code の子の本題・後続のターンが成功し、出力の JSON に `usage` があれば、結果 JSON の `notes` に「使用量: 」で始まる 1 行（`input_tokens`・`cache_creation_input_tokens`・`cache_read_input_tokens`・`output_tokens`・`num_turns`・`total_cost_usd` のうち値のあるもの）を載せる。プリフライトには付けず、履歴には書かない。
- 親単位のロックパスは `.harness/state/skills/agent-dispatch/.locks/<親ID>.lock`。ロック取得後、履歴の探索・照合・保存先の確定・子の実行・送信後の保存を行う。履歴の更新は一時ファイルへ書いて置換する。
- 旧配置のパスは `<codex|claude>/YYYY/MM/<親ID>/<テーマキー>.md` と `<codex|claude>/.locks/`。

## 生ログのバックアップ

- 保存先は `.harness/state/skills/agent-dispatch/YYYY/MM/<親ID>/<依頼先>/backups/<子ID>.jsonl`。Git 管理外で、`scan_parent` が探す `*.md` の履歴とは別の下位フォルダにあり、履歴の探索・拒否に影響しない。同じ子につき最新の1本だけを持ち、後続のターンで上書き更新する。親ロックの下で、一時ファイルを経て原子的に置換する。
- 試みるのは、プリフライトを含む各ターンで、送信後の概要履歴の保存が成功し、そのターンが成功し、子 ID が確認済みのときだけ。タイムアウト・中断・非ゼロ終了・ID 不一致・ID 未確認のターンでは試みない。
- 正本は、回答のパスではなく子 ID で探す。内容の ID（Claude は `sessionId`、Codex は最初の `session_meta` の `payload.id`、Antigravity は先頭 500 行内の子 ID 一致）でも照合する。
  - Claude：`CLAUDE_CONFIG_DIR`（既定 `~/.claude`）の `projects/*/<子ID>.jsonl`。
  - Codex：`CODEX_HOME`（既定 `~/.codex`）の `sessions/**/rollout-*-<子ID>.jsonl` と `archived_sessions/rollout-*-<子ID>.jsonl`。revert でできる `_<id>` 付きのファイルと圧縮（`.jsonl.zst`）は対象外。
  - Antigravity：`~/.gemini/antigravity-cli/brain/<子ID>/.system_generated/logs/transcript.jsonl`（ディレクトリ名と子 ID が一致するもの）。
- 次の場合は保存せず旧バックアップを保持する。候補が1件に定まらない、リンク、信頼領域（上記の探索先）の外、読取り中に変化した、UTF-8 でない、128 MiB を超える、保存に失敗した。末尾の不完全な行は切り詰めて保存する。
- 結果 JSON の `notes` に、成功時は「生ログのバックアップ: 更新した（N 行）」、保存しなかったときは「生ログのバックアップ: 未取得（理由。旧バックアップは保持）」を載せる。`notes` と履歴に、正本の絶対パスと生ログの内容は書かない。
- バックアップの失敗は、送信結果・終了コード・再送禁止を変えない。
- 回答で申告されたログパスは補助である。パスが申告された場合は、ID で見つけた正本と一致するときだけバックアップし、一致しなければ未取得とする。申告がなくても（`target_session_log_path` が `null` でも）バックアップは行う。
