# リポジトリ経験知の保存方針

リポジトリ作業で得た成功、失敗、獲得した手順や能力を、条件と根拠に沿って整理する。経験した担当者は観測と限界を報告し、親は、ユーザーが禁止していなければ確認なしで自セッションの中期を整理し、学びごとに長期への採否・統合・保存まで担う。実行手順の正本は [repository-memory Skill](../../../.agents/skills/repository-memory/SKILL.md) に置く。

短期記憶はセッション内の作業継続に使い、compact 要約は中期保存の証拠ではない。中期記憶はセッション単位の要約と学習過程を `sessions/YYYY/MM/` に保存し、観測と仮説を区別する。長期記憶は共有価値を評価して選択・統合した経験知を `long-term/YYYY/MM/` に置き、根拠・条件・限界を残す。新規長期記憶は中期出典をたどれるようにする。新しい記録は最初から `long-term/YYYY/MM/<ID>.md`・`sessions/YYYY/MM/<フォルダ>/` に置く。旧い置き場所（`long-term/` 直下、`sessions/` 直下）の記録は、この配置に移す（ID は変えない）。旧記録からの移行は元位置と限界を残す例外とする。`.harness/state/memory/index.md`（索引）は有効分（反映済み・失効以外）の長期記憶を、`MEMORY.md`（要約）は全件を案内する。この2つと `index/<Skill名>.md`・`.build-state.json` は追跡しない生成物で、`harness.py memory build` と Hook（SessionStart、および Codex・Claude Code の SubagentStart）が長期記録から作る。構成は [記憶フォルダの README](../../../.harness/state/memory/README.md) に置く。中期と長期の記録はいずれも Git 共有対象であり、中期保存は長期採用を意味しない。

記録の front matter は `schema_version: 2`（キーと値の決め方は [repository-memory の recording.md](../../../.agents/skills/repository-memory/references/recording.md) の「記録の ID・形式・分類」）。新しい記録は v2 で書く。長期の `summary` は50字以内・1行で、参照の誘導だけを書く。値が欠けた v1 記録は、本文の H1・「関連 Skill」行から補って読む。既存の記録の本文は書き直さず、例外は移行での front matter の補完と、移動に伴う相対リンクの書き換えだけである。

記録は親の既定の自動保存とし、ユーザーの保存禁止、作業範囲の限定、書込み権限なし・読取り専用、純粋な質問・相談、判断が曖昧な場合は、中期・長期・未完マーカーを書かず、許された経路で候補と根拠を報告する。子には継承せず、子は保存先の所有権が明示された場合だけ保存できる。保存禁止は会話の文脈だけで保持し、compact・clear・resume の後に不明なら書かない。自動で保存したときは返信にパスと一行要約、長期の採用・統合・失効を列挙し（保存しないときも理由を一行書く）、記憶ファイルは未コミットで残るため、コミット・PR の対象は依頼範囲で決める。記憶ファイルは主たる修正とは別のコミットにし、含めないと指示されたときは含めず、含める・含めないを報告する。許可されても秘密、個人情報、生ログを共有しない。例外は `author` の git ユーザー名だけである（コミットの author と同じ値で、Git 履歴で共有済み。推論）。コミット前の検索は `author` キーを除いて行う。個人の好みや端末固有の情報は共有記録の対象外とする。必須規約と確定設計は `.harness/docs/` に置き、記憶は現行指示や規約を上書きしない。

記録ファイルは作成者だけが書く。索引・要約は生成物なので手で編集せず、採用の前に pull して `memory build` で生成を最新にする。既存の長期記録への統合だけ同時編集が起こりうるため、[並行作業の手順](parallel-work.md) に従う。更新直前に現状を確認し、競合時は上書きせず再評価する。複数ファイルの原子性は保証されない。

次回は既存記録の作業中状態、未評価、採用先・リンク・索引・要約の不一致を確認し、現行の指示と権限を再判定してから復旧する。検出は残った記録に限られ、記録前の強制終了やイベント未配送では未完自体を検出できない場合がある。記録の契機は Stop Hook の促しと作業の区切りでの整理であり、SessionEnd Hook は出力がモデルに届かないため使わない。Stop Hook は Codex・Claude Code・Antigravity の各環境で、このセッションの summary（定型行 `- 実際のセッションID：<session_id>` が完全一致するもの。Antigravity では `conversationId`）が未作成、または前回の促しから更新されていない場合に、10ターンごと、またはそのターンに作業の兆候（ファイル編集、ツール結果のエラー、サブエージェントの使用、ツール呼出し5回以上）があり、まだ促していないか前回の促しから3ターン以上空いているとき、更新がないまま最大3回まで（数値は既定値で、正本は [促しの設定ファイル](../../../.agents/skills/repository-memory/references/stop-nudge.json) と [説明](../../../.agents/skills/repository-memory/references/stop-nudge.md)。Hook は Stop のたびに読み、チャットの指示で編集すれば次の Stop から反映される）、Skill の「Stop の促しを受けたとき」に従うよう求める文と、書き写すセッションID の定型行を送る（手順の正本はその節）。兆候は Hook 入力の `transcript_path`（Antigravity は `transcriptPath`）の末尾512KBだけで判定し、読めない・形式が想定外なら兆候なしとして扱う。サブエージェントのターンと、促しで継続したターン（Codex・Claude Code は `stop_hook_active` / `agent_id`、Antigravity は `continuationActive` または `terminationReason != "NO_TOOL_CALL"`）は数えない。Hook は記憶を書かず、ターン数・前回促しのターン・促し回数・summary の更新時刻だけを Git 管理外の `.harness/state/memory/context/<環境>/` に書く（保存禁止のセッションでも同様。summary の内容や未完の意味は保存しない）。促しは指示の送出であり表示や実行を保証せず、記録前の強制終了、未配送、促しの無視は検出できない。

## 長期記憶の改善ループ

長期記憶は、作業手順・規約・Hook・テストなどの正本へ反映したら、本文の状態行を「反映済み」にして再生成し、`index.md` から外して `MEMORY.md` にだけ残す。外した後に同じ失敗が再発したら、状態行を戻して再生成し、`index.md` へ戻す。反映した知見は正本側を正とし、条件・限界・未確認・過程は記憶の本文に残す。

改善は、ユーザーと壁打ちしながら進め、計画をレビューしてからユーザーの確認を受けて実施する。手順の正本は [repository-memory Skill](../../../.agents/skills/repository-memory/SKILL.md) である。

主たる修正と記憶ファイルは別々のコミットにし、続けて作る。反映先と記憶の状態のずれは、この 2 つのコミットの間だけにする（手順は Skill）。

## 索引の注入と整理の案内

Codex・Claude Code の SessionStart（startup / resume / clear / compact / fork）と SubagentStart、および Antigravity の SessionStart は、注入の前に生成物の指紋（`.build-state.json`）を確かめ、入力が変わっていれば `harness.py memory build` で作り直してから索引を追加コンテキストに送る。生成のロックが取れなければ待たず、既存の生成物を使う。UserPromptSubmit（Antigravity は PreInvocation）は生成しない。Antigravity は SubagentStart に非対応のため、親が `.harness/state/memory/index.md` から関連知見を選んで子へ渡す。同じサイズ・mtime のまま内容だけ変わった場合は `memory build --force` で作り直す。

出力上限は JSON を復号した文字数で10000文字未満とする。Codex と Antigravity は文字化け・プロンプト制約回避のため JSON を ASCII（`\uXXXX` エスケープ）で出力するが、上限はエスケープ前の文字数で数える。収まるかは索引の長さだけで判定し、閾値は10000文字から JSON の外枠と前置きの最大長を引いた値に固定する（作業中の候補の有無で判定は変わらない）。収まれば索引の全文を送る。超えれば、途中で切らず、Skill ごとの目次（`index/<Skill名>.md` のパスと件数）と、関連 Skill なしの記録の題名とリンクを送り、作業で使う Skill のファイルを読む指示を添える。

生成に失敗したときは既存の生成物を使う。生成物も無ければ、有効・見直し必要の記録の題名とリンクを `long-term/` から直接求めた一覧と、`memory build` の案内を送る。記憶フォルダが無ければ何も送らない。記録を足したら `memory build` を実行して生成物を作り直す。記憶フォルダは `validate` の対象外で、書式や生成物の一致は検査しない。

親の UserPromptSubmit（Antigravity は `PreInvocation` かつ `invocationNum == 0` の初回のみ）は、索引が100行以上なら会話ごとに原則一度、返信で整理を勧める指示を送る。行数は `\n` 区切りで数え、末尾の改行は行に含めず、空文字は0行とする（`\u2028` などの Unicode 行区切り文字は行区切りにしない）。閾値未満では状態ディレクトリもロックも作らない。閾値を会話の途中で超えた場合は次の入力時（Antigravity は次回起動時）に検知する。状態を書いてから指示を出力するため、状態の書込みに失敗した場合は出力せず、重複より出し漏れを避ける側に倒れる。送出は実際の表示を保証しない。状態は Git 管理外の `.harness/state/memory/context/` に環境とセッション識別子（Codex・Claude Code は `session_id`、Antigravity は `conversationId`）別で保存し、保持期間（既定30日）を過ぎたものは [log-cleanup.md](log-cleanup.md) の削除で消える。Codex・Claude Code の clear / fork は新しい会話として扱い（既存の状態ファイル、Stop の状態を含む）、状態が無ければ何も作らず、resume は同じ会話として扱う。

Claude のコマンドは CLAUDE_PROJECT_DIR 内に環境別 Hook があることを確かめ、なければ Git root を使う。Codex は公式 Hook 仕様の session cwd を前提に Git root を求める。Antigravity の Hook（`.agents/hooks.json`）は作業ディレクトリが `.agents/` 固定で起動するため、コマンドに `--no-cache --project ..` を明示して `.agents/uv.cache/` の未管理生成を防ぐ。この4件は直接起動への移行を保留した例外。詳細は [Codex Hooks](https://learn.chatgpt.com/docs/hooks) と [Claude Hooks](https://code.claude.com/docs/en/hooks)。

Claude Code はリポジトリのルートから起動する（サブディレクトリから起動すると Hook が発火しないことがある）。

SessionStart（Codex・Claude Code は startup / resume / clear / compact / fork）では、既存 summary に行頭の定型行 `- 記録状態：作業中`（全角・半角コロン、前後の空白を許容、値は完全に「作業中」）があれば作業中の記録として検出する。否定文、選択肢の併記、別行の記述、front matter は検出しない。検出は、summary の `- 実際のセッションID：<値>` が Hook 入力の `session_id`（Antigravity は `conversationId`）と一致する記録（自分のセッションの記録）と、それ以外（他のセッションの記録）に分ける。該当 ID がなければすべて他のセッションの記録として扱う。通知するのは自分のセッションの記録（行頭 `このセッションの記録: `。名前は最大10件と「他」）と走査不完全だけで、他のセッションの記録は通知しない。フォルダ名の `s-` は記録用の ID で、実際のセッションID（プラットフォームの ID）とは別であり、対応は推定しない。自分の記録は現行の指示と権限を確かめて続きを書き、他のセッションの記録は確認だけにして書き換えず、放置かどうかは判定しない（Skill の「再開と作業中の記録の復旧」）。走査は `sessions/YYYY/MM/` の下と、旧い置き場所の `sessions/` 直下のディレクトリを名前の降順に最大1000件、summary ごとに64 KiBまでで行う。件数が上限を超えても通知しない（上限外は読まない）。symlink・64 KiB 超・読取失敗のときは不完全と通知する。上限外や定型行以外の表記による見落としがある。索引が読めなくても自分の記録の通知は出力する。未評価や採用先・リンク・索引・要約の不整合は自動検出せず手動確認する。記録がなければ検出できない。
