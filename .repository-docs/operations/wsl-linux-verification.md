# WSL の Linux で検証する手順

Windows の端末で作業していて Linux 実機がないとき、WSL2 の Linux ディストリビューション（Debian など）で Linux 側の検査（単体テスト・`harness.py validate`・`check`・配備の dry-run など）を行う手順である。実行経路や権限の違いが結果に影響する検証は、先に [sandbox 検証と shell 操作](sandbox-verification.md) も読む。

## 使う場面と範囲

- Linux 実機または CI が使えるときは、そちらを優先する。WSL は Windows 上の Linux カーネルでの確認であり、実機の代わりに使う場合は、報告にその旨を書く。
- 対象は、作業ツリーを変更せずに実行できる検査に限る。作業ツリーへの書込みを伴う作業（実装・編集・コミット）は WSL では行わない。
- WSL の検証は、親が直接実行する。読取り専用の役割（`review`・`verify`）は、編集禁止や Bash の許可リストにより `wsl` を実行できないことがある。実行できるかは起動条件で確かめ、親が実行した結果は、独立した検証としては報告しない。

## 事前確認

1. `wsl -l -v` で、ディストリビューションの名前と版（VERSION が 2）を確認する。停止中でもコマンドの実行時に自動で起動する。
2. 次を WSL 内で確認する。`python3` は不要である（`uv` が必要な版の Python を取得する）。
   - `git --version`
   - `uv` の場所（`which uv`）。`~/.local/bin` が `PATH` にない場合がある。
3. コピーの作成と `uv sync` のネットワーク取得は、書込みと通信を伴う。ユーザーの承認が必要か、事前に確かめる。承認は、その検証1回に限る。

## 方針

- Windows の作業ツリーと `.venv` は変更しない。`.venv` は OS 固有であり、`/mnt/c` 上で Linux 用の `uv sync` を実行しない。
- 作業ツリーを `.git` ごと WSL のホーム（Linux のファイルシステム）へコピーし、コピーの上で検査する。検査が終わったらコピーを削除する。
- コピーは、コピーした時点の状態である。コピー後に Windows 側のファイルを変更したら、検査結果は無効になる。コピーし直す。
- 原因の切り分けのための編集（対象ファイルを変更前の版へ戻すなど）は、コピーの中だけで行う。Windows 側のファイルは変更しない。
- WSL の操作は、スクリプトファイルに書いて実行する。Git Bash から `wsl -- bash -lc '<複数行>'` のように直接渡さない。

## 手順

以降の `<distro>` はディストリビューション名、`<repo>` は Windows の作業ツリーの WSL からのパス（`/mnt/c/...`。`wslpath -a '<Windows のパス>'` で得られる）、`<copy>` は検証用コピー（例：`$HOME/wsl-verify`）である。スクリプトはリポジトリの外（Git 管理外の一時領域）に置く。

### 1. コピーを作る

`.venv` と `uv.cache` は除外する（Windows 用で、Linux では使えない）。

```bash
export PATH="$HOME/.local/bin:$PATH"
copy="$HOME/wsl-verify"
rm -rf "$copy" && mkdir -p "$copy"
cd <repo>
tar --exclude=./.venv --exclude=./uv.cache -cf - . | tar -xf - -C "$copy"
```

### 2. コピーを Linux 用に補正する

Windows の `.git/config` と行末が残っていると、`git status` が全ファイルを変更ありと誤判定する。配備の `source_dirty` のような `git status` に依存する結果も、実際より大きくなる。次の順に補正する。

```bash
cd "$copy"
git config core.autocrlf false
git config core.filemode false
git config core.symlinks true
git config core.ignorecase false
git ls-files -z --eol | tr '\0' '\n' | grep -P '^i/\S+\s+w/crlf' | sed -E 's/^[^\t]*\t//' \
  | while IFS= read -r f; do sed -i 's/\r$//' "$f"; done
rm -f .git/index && git reset -q
```

補正の後に、コピーの `git status --porcelain` と Windows 側の `git status --porcelain` を、パスの一覧（状態の記号を除く。`cut -c4-`）で比べる。索引を作り直すため、Windows 側でステージ済みのファイルは、コピーでは未追跡（`??`）または変更（` M`）と表示される。表示の違いは差とみなさない。

- コピー側にだけ現れたファイル（Windows 側では変更がないもの）は、行末の混在によるずれである。コピーの中で `git checkout -- <パス>` により戻す。Windows 側のファイルには触れない。両側の一覧をファイルに書き出すと、コピー側にだけ現れたパスを `comm` で取り出せる。

  ```bash
  # Windows の作業ツリーで：git status --porcelain --untracked-files=all | cut -c4- | sort > win-status.txt
  cd "$copy"
  git status --porcelain --untracked-files=all | cut -c4- | sort > wsl-status.txt
  comm -13 win-status.txt wsl-status.txt | while IFS= read -r f; do git checkout -- "$f"; done
  git status --porcelain --untracked-files=all | cut -c4- | sort | diff win-status.txt - ; echo "diff_exit=$?"
  ```
- パスの一覧が揃うまで、次へ進まない。揃わないまま実行した検査の結果は、報告に使わない。

### 3. 環境を作る

uv のキャッシュは、コピーのルート配下の `uv.cache` を指定する。

```bash
cd "$copy"
uv --cache-dir "$copy/uv.cache" sync
./.venv/bin/python --version
```

### 4. 検査を実行する

Linux の Python（`./.venv/bin/python -X utf8`）で、Windows で実行した検査と同じコマンドを実行する。各コマンドの終了コードを控える。ドット始まりのパスのテストは `unittest discover -s <ディレクトリ> -p <ファイル名> -v` で実行する。

```bash
cd "$copy"
./.venv/bin/python -X utf8 -m unittest discover -s <テストのディレクトリ> -p <ファイル名> -v; echo "exit=$?"
./.venv/bin/python -X utf8 .harness/scripts/harness.py validate; echo "exit=$?"
./.venv/bin/python -X utf8 .harness/scripts/harness.py check; echo "exit=$?"
```

`unittest` はスキップ数も確認する。Windows でスキップされるテスト（symlink の権限など）が Linux では実行されるため、件数が Windows と異なる場合がある。

Python 3.10 だけの環境では、`uv run --no-sync` で Hook を実行する隔離リポジトリのテスト（`test_antigravity_memory_context.py` の `ProcessTests.test_configured_hook_commands_in_isolated_spaced_repo`）は、`tomllib` も `tomli` もないためスキップになる。スキップのテスト名と理由を報告に含める。Python 3.11 以上を使う検証では実行される。

失敗の原因が変更によるものか分からないときは、[回帰かどうかの切り分け](#回帰かどうかの切り分け)に従う。

### 5. 片付ける

```bash
rm -rf "$HOME/wsl-verify"
```

一時ディレクトリで配備の dry-run などを行った場合は、それも削除する。削除後に、コピーの有無を確認する。

## スクリプトの実行

手順の各ブロックをスクリプトファイルに書き、PowerShell から次の形で実行する。

```powershell
wsl -d <distro> -- bash /mnt/c/<スクリプトのパス>
```

- スクリプトは PowerShell から実行する。Git Bash から `wsl` に `/mnt/c/...` のパスを渡すと、パスが変換されて見つからない。
- スクリプトの先頭に `export PATH="$HOME/.local/bin:$PATH"` を書く。非ログインシェルでは `uv` が見つからない。
- 各コマンドの終了コードを出力に含める。パイプ（`| tail` など）は終了コードを隠すため、終了コードが必要なコマンドには付けない。
- 出力が長いときは、ログをファイルへ書き、末尾と件数だけを表示する。

## 回帰かどうかの切り分け

Linux で失敗したテストが、変更による回帰かどうかを確かめる。コピーの中で、変更したファイルを変更前（`HEAD`）の版へ戻し、同じテストを再実行する。終わったら、変更後の版へ戻す。

```bash
cd "$copy"
cp <変更したファイル> "$HOME/<退避名>"
git show HEAD:<変更したファイル> > <変更したファイル>
./.venv/bin/python -X utf8 -m unittest discover -s <テストのディレクトリ> -p <ファイル名> -k <テスト名> -v; echo "exit=$?"
cp "$HOME/<退避名>" <変更したファイル>; rm "$HOME/<退避名>"
```

変更前でも同じ失敗が再現すれば、変更による回帰ではない。報告には、変更前の版での結果を含める。

## 失敗の切り分け

| 症状 | 次に確認すること |
|---|---|
| `mkdir: cannot create directory ''` など、変数が空になる | スクリプトをファイルで渡しているか。Git Bash から直接渡すと、パス変換と引用で変数が展開されない |
| `wsl` の実行で `C:/Program Files/Git/mnt/c/...: No such file or directory` になる | Git Bash から実行していないか。PowerShell から実行する |
| `uv: command not found`（終了コード 127） | スクリプトの先頭で `PATH` に `~/.local/bin` を足しているか |
| Windows で通るテストが、Linux だけ `ModuleNotFoundError: No module named 'tomli'` で失敗する | そのテストが一時ディレクトリに作る隔離リポジトリを、コピーの `.venv` とは別の環境として調べる。隔離リポジトリで `uv run --no-sync` が使う Python が 3.10 のときは、`tomllib` も `tomli` もない |
| 失敗が変更による回帰か分からない | [回帰かどうかの切り分け](#回帰かどうかの切り分け)で、変更前の版でも再現するか確かめる |
| コピーの `git status` が、ほぼ全ファイルを変更ありとする | 手順 2 の補正（4つの `core.*` と行末）と、索引の作り直しを行ったか。Windows 側の一覧と揃っているか |
| `source_dirty` など `git status` に依存する結果が、Windows より大きい | 上と同じ。補正の後に、コピーの `git status` が Windows 側と一致しているか |
| テストの件数やスキップ数が Windows と違う | スキップの内訳（権限・OS 依存）を確認する。件数が減っていれば、`unittest discover` の対象ディレクトリとファイル名を確認する |

## 報告に書くこと

- 実行環境：ディストリビューションと版、Python の版、コピーを補正した内容（行末・`core.*`・コピー内で戻したファイル）。
- 検査ごとに、コマンド・終了コード・件数とスキップ数。スキップしたテストは名前と理由を書く。
- 失敗があれば、変更前の版での再現の有無（[回帰かどうかの切り分け](#回帰かどうかの切り分け)）。
- 未確認の範囲と、独立した検証ではないこと（親が直接実行した場合）。
- コピーと一時ファイルを削除したこと。
