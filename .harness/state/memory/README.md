# 記憶フォルダの案内

Git で共有する中期・長期の経験知を置きます。保存の方針は [保存方針](../../docs/operations/repository-knowledge.md)、手順は [repository-memory Skill](../../../.agents/skills/repository-memory/SKILL.md) を参照してください。

## 構成

```
.harness/state/memory/
  README.md                      # この文書（追跡する）
  .gitignore                     # 生成物を無視する
  index.md / MEMORY.md           # 生成物（追跡しない）
  index/<Skill名>.md             # 生成物。Skill ごとの索引（追跡しない）
  .build-state.json              # 生成物。入力の指紋（追跡しない）
  context/                       # Git 管理外の Hook と索引生成の実行状態
  long-term/                     # 長期記録。1記録1ファイル
  sessions/                      # 中期記録。セッションごとのフォルダ
```

長期記録は `long-term/YYYY/MM/m-<uuid>.md`、中期記録は `sessions/YYYY/MM/YYYY-MM-DD-s-<uuid>/` に置く（作成月で分け、置いた後は動かさない）。新しい記録は最初から `long-term/YYYY/MM/<ID>.md`・`sessions/YYYY/MM/<フォルダ>/` に置く。旧い置き場所（`long-term/` 直下、`sessions/` 直下）の記録は、この配置に移す（ID は変えない）。

## 生成物

- `index.md`：有効・見直し必要の長期記録を Skill 別に並べた索引。Hook が注入する入口。
- `index/<Skill名>.md`：`index.md` の Skill の節を1つずつ分けたもの。
- `MEMORY.md`：反映済み・失効を含む全件の一覧。重複判定に使う。

生成物は `harness.py memory build` が長期記録の front matter と本文の状態行から作る。SessionStart と SubagentStart の Hook も、入力が変わっていれば作り直す。clone 直後は存在しないが、最初の Hook か `memory build` で作られる。生成物は追跡しないので、手で編集せず、他の人の追加は pull してから再生成して取り込む。長期記録の状態を変えるときは、本文の状態行を更新して再生成する。
