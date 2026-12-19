# 文書の入口

`.harness/docs/` はハーネスの文書の置き場です。リポジトリ固有の指示と文書は [別の入口](../../.agents-docs/index.md) に置きます。

- [harness-overview.md](harness-overview.md): 詳細構成、成果物・外部参照の配置と更新先
- [architecture.md](architecture.md): ハーネスの情報の流れと各ファイルの役割（Codex・Claude Code・Antigravity の権限制御・Hook の構成と限界を含む）
- [conventions.md](conventions.md): 設定・検索・検査・知識・セッションの分割の運用規約
- [evidence-policy.md](evidence-policy.md): 事実主張と根拠の対応、主張の状態、統合時の照合に関する共通規約
- [setup.md](setup.md): 環境構築とハーネスの検査コマンド
- [記憶体系の再設計資料](design/memory-redesign-design.md): v2（実装済み）の仕様。記録の置き場、front matter、索引の生成と注入、Hook。現行の保存方針や手順は下記を参照
- [長期記憶の反映と参照解除の設計](design/memory-consolidation-design.md): v2（実装済み）の仕様。生成物化した索引と要約、状態語と定型行、再発の扱い、改善の進め方、構造検査。現行の保存方針や手順は下記を参照
- [メモリ管理の全体ワークフロー](design/memory-workflow.html): v2（実装済み）の流れを図にした HTML。ノードをクリックすると設定・出力サンプル・根拠を表示
- [ログ・実行状態の保持期間つき削除の設計](design/log-cleanup-design.md): v1（実装済み、有効化は段階的）の設計。仕組みと設計判断、対象ログの出力元と残るもの、削除までの期間、期間の変更方法。運用の正本は下記の operations/log-cleanup.md

長期経験知は `.harness/state/memory/index.md`（生成物。構成は [README](../../.harness/state/memory/README.md)）から探します。セッション単位の中期記憶との関係は保存方針を参照します。
- [operations/repository-knowledge.md](operations/repository-knowledge.md): 経験知の保存方針
- [operations/subagent-history.md](operations/subagent-history.md): 履歴 Hook の参照方法（Codex と Claude Code）
- [operations/compact-plus.md](operations/compact-plus.md): compact-plus Hook の設計と運用（共通の概要、Codex 版、Claude 版）
- [operations/log-cleanup.md](operations/log-cleanup.md): ログ・実行状態の保持期間つき削除（対象、保持日数、安全策、設定、手動実行、Hook の登録）
- [operations/parallel-work.md](operations/parallel-work.md): 複数の親セッションが同時に作業するときの調整
- [operations/plan-template.md](operations/plan-template.md): 計画書の作成の規則とテンプレート（第三者製の計画書作成用 Skill を使わないとき）

導入先の追加規定は `.agents-docs/index.md` に記載します。
