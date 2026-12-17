# 文書の入口

`.repository-docs/` はリポジトリ運用の文書・参考資料の置き場で、導入先の主コンテンツ用 `docs/` と区別します。

- [harness-overview.md](harness-overview.md): 詳細構成、成果物・外部参照の配置と更新先
- [architecture.md](architecture.md): ハーネスの情報の流れと各ファイルの役割（Codex・Claude Code・Antigravity の権限制御・Hook の構成と限界を含む）
- [conventions.md](conventions.md): 設定・検索・検査・知識・セッションの分割の運用規約
- [evidence-policy.md](evidence-policy.md): 事実主張と根拠の対応、主張の状態、統合時の照合に関する共通規約
- [setup.md](setup.md): 環境構築とハーネスの検査コマンド
- `examples/` はユーザーが必要に応じて参考資料を保存する場所です。
- [記憶体系の再設計資料](examples/memory-redesign-design.md): v2（実装済み）の仕様。記録の置き場、front matter、索引の生成と注入、Hook。現行の保存方針や手順は下記を参照
- [長期記憶の反映と参照解除の設計](examples/memory-consolidation-design.md): v2（実装済み）の仕様。生成物化した索引と要約、状態語と定型行、再発の扱い、改善の進め方、構造検査。現行の保存方針や手順は下記を参照
- [メモリ管理の全体ワークフロー](examples/memory-workflow.html): v2（実装済み）の流れを図にした HTML。ノードをクリックすると設定・出力サンプル・根拠を表示
- [examples/claude-settings.sample.md](examples/claude-settings.sample.md): Claude Code の権限設定の参考例です。初期有効の設定の正本は `../.claude/settings.json` です。
- [examples/codex-config.sample.toml](examples/codex-config.sample.toml): Codex の設定項目を調べるときの参考例です。このリポジトリの Codex 設定の正本は `../.codex/config.toml`、ハーネス設定の正本は `../.harness/config/harness.toml` です。

長期経験知は `.repository-state/memory/index.md`（生成物。構成は [README](../.repository-state/memory/README.md)）から探します。セッション単位の中期記憶との関係は保存方針を参照します。
- [operations/repository-knowledge.md](operations/repository-knowledge.md): 経験知の保存方針
- [operations/subagent-history.md](operations/subagent-history.md): 履歴 Hook の参照方法（Codex と Claude Code）
- [operations/compact-plus.md](operations/compact-plus.md): compact-plus Hook の設計と運用（共通の概要、Codex 版、Claude 版）
- [operations/parallel-work.md](operations/parallel-work.md): 複数の親セッションが同時に作業するときの調整
- [operations/plan-template.md](operations/plan-template.md): 計画書の作成の規則とテンプレート（第三者製の計画書作成用 Skill を使わないとき）
- [operations/sandbox-verification.md](operations/sandbox-verification.md): 実行経路や権限の違い（sandbox・通信・書込み権限・shell・外部 CLI・Hook）が結果に影響する検証の前に読む。実効設定、OS・CLI の違い、文字コード、失敗の切り分け
- [operations/wsl-linux-verification.md](operations/wsl-linux-verification.md): Windows の端末から WSL2 の Linux で検査するときに読む。作業ツリーのコピーと Linux 用の補正、環境の作成、検査の実行、報告に書くこと

導入先の追加規定は `.repository-docs/local/index.md` に記載します（導入先だけにあるファイルです）。
