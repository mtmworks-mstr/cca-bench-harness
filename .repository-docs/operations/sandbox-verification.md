# sandbox 検証と shell 操作

実行経路や権限の違い（sandbox・通信・書込み権限・shell・外部 CLI・Hook）が結果に影響する検証を計画・実行するとき、またはその失敗を調べるときに読む。
一時ディレクトリはデータを分ける手段であり、OS sandbox による権限制限とは別である。

## 実行前に決める

1. 既存 fixture や成功済みの方法を優先し、検出したい失敗に必要な最小の確認を選ぶ。新しい sandbox や大規模な事前検査を既定にしない。
2. 起動引数、管理・ユーザー・プロジェクト設定、役割、Hook を照合し、現在の実効制限を確認する。見るのは、対象の子プロセスが受け取る制限（書込み範囲・通信・承認）で、対象操作がその範囲内と分かれば次へ進む。食い違えば設定を照合し直す。秘密の値や設定全文は記録しない。
3. 必要な通信、全書込み先（CLI の状態・認証先・ログ・TEMP/TMPDIR・cache・ツール保存先）、必要な出力形式を確認する。Windows の一時パスは[短縮パスの確認手順](#一時ディレクトリと短縮パス)にも従う。設定だけで不足が分かる場合、実モデル試験を失敗確認のために起動しない。全書込み先が書込み可能と分かれば次へ進む。
4. 通信や書込みが不足するときは、認められた対象操作に必要な最小権限を審査する。恒久設定の変更や制限の全解除を既定にしない。
5. `uv lock` の成功は wheel・cache・ツールの準備完了を意味しない。準備と offline 検査を分け、uv の cache は対象リポジトリの絶対ルート配下 `uv.cache` を指定する。依存の準備（`uv lock`・`uv sync`）は必要な場合に限り、終了 0 を確かめてから進む。準備済みなら、準備を繰り返さず対象の offline 検査へ進む。

## 実行経路を揃える

通常ターミナルの成功は、agent shell・子 CLI・Hook の成功を保証しない。
OS だけで shell を決めず、実際の `powershell.exe` 5.1、`pwsh` 7、`sh`、`bash`、Git Bash、WSL を区別する。
実行ファイルの実体とバージョン、cwd、profile、環境、権限を対象と揃える。PATH の先頭候補が実行中の親と同じとは限らない。これらがすべて対象と一致すれば次へ進み、異なれば対象の経路で取り直す。
shell や子 CLI の指定を変えても、外側の制限を拡張できるとは限らない。指定を変えて通っても対象の成功とせず、対象の経路で再確認する。

| 経路 | 確認する境界 |
|---|---|
| Codex CLI | 引数・設定と管理制約、OS sandbox と承認を分ける。MCP 等の別経路にも同じ制限が及ぶと決めつけない。Windows の elevated もコマンド自体が管理者であることを意味しない。 |
| Claude Code CLI | 現行の内蔵 sandbox は native Windows 非対応。WSL2/Linux では有効設定と前提を確認する。native Windows でも外側の制限・permission・Hook は別に確認する。 |
| Hook | Claude の shell/exec 形式を区別する。このハーネスの Claude 設定は `shell: bash`、Codex は Windows とその他の command を分ける。Hook・MCP 等の適用範囲は内蔵 sandbox の shell コマンドやその子と異なる。 |

手動の通常ターミナルや Claude の `!` を同条件とみなさず、対象の経路で確認する。

## shell と文字コード

### Windows

- UTF-8 文書は `Get-Content -LiteralPath <path> -Encoding UTF8` で読む。日本語の編集は UTF-8 対応パッチまたはスクリプトファイルと argv を使い、PowerShell の文字列パイプを避ける。
- stdin とファイルの encoding は別に確認する。`-X utf8` は既に壊れた stdin を復元しない。保存後は実ファイルと diff を UTF-8 で確認し、表示の文字化けだけで保存破損と断定しない。
- 不要な `powershell -Command` の二重起動を避け、解釈層と変数展開を確認する。パスを引用し、PowerShell のファイル操作には `-LiteralPath` を使う。
- 外部コマンド直後の `$LASTEXITCODE` と PowerShell の例外を別に確認する。native の非ゼロ終了が自動的に `catch` されるとは限らない。

#### 一時ディレクトリと短縮パス

Windows PowerShell に一時ディレクトリを cwd として渡すときは、本試験の前に次を行う。

1. `TEMP`・`TMP` と作成したパスに、`~1` などを含む 8.3 短縮名がないか確認する。親が一時ディレクトリを作成・読取りできても、子 PowerShell のカレントディレクトリ取得時に短縮名の展開が拒否される場合がある。
2. 短縮名そのものを検証する試験を除き、作成済みの一時ディレクトリのパスを正規化してから fixture の各パスを組み立てる。Python では `temp_root = Path(temp).resolve()` とし、cwd・一時リポジトリ・関連する cache のパスをこの基点から作る。正規化後に短縮名が解消され、同じディレクトリを指すことを確認する。利用者の `TEMP`・`TMP` やプロセス全体の一時領域設定を変更する対処は既定にしない。
3. 対象と同じ shell・権限・sandbox・起動経路で代表1件を実行し、子の終了コード・stdout・stderr と期待する出力を確認してから本試験へ進む。JSON などの出力を期待する試験では、終了0でも stdout が空なら成功にしない。JSON 解析より先に stderr を確認する。

`UnauthorizedAccessException` や `GetLongPathName` を伴うアクセス拒否では、同じ一時ディレクトリの短縮表記と省略のない表記を比較する。Python では `os.path.samefile()` で同一性を確認できる。場所や権限を同時に変えず、パス表記だけを変えて差を確かめる。制御元が特定できなければ、sandbox・ACL・EDR のどれが原因かは未確認として報告する。

### Linux / WSL と Git Bash

- 実際の `sh` / `bash`、cwd、引用したパス、locale、`TMPDIR`、所有権と書込み可能性を確認する。既定値を決めつけず、Windows パスや PowerShell 構文を流用しない。書込み先に作成・削除でき、パスが引用して解決できれば次へ進む。
- Git Bash では MSYS のパス変換を確認し、必要な呼出しだけで対処する。一律に全操作の変換を無効化しない。引数が意図したパスで子に渡ると分かれば次へ進む。

## 失敗の切り分け

起動・通信・ファイル権限・cache/依存・処理・観測に分け、子プロセスの終了状態、stderr、期待する出力まで確認する。外側の終了 0 だけでは成功にしない。

| 症状 | 次に確認すること |
|---|---|
| Winsock 10013（WSAEACCES、アクセス権による通信拒否） | 対象経路の通信先、実効制限と必要な承認。ファイアウォール以外の権限拒否でも起きる |
| Windows 5（ERROR_ACCESS_DENIED）、POSIX EACCES | 実際の書込み先、所有権、権限と sandbox。両者は別体系で、同じ事象とは限らない |
| Windows 32（ERROR_SHARING_VIOLATION、共有違反）、POSIX EBUSY | 対象ファイルの使用状況と競合するプロセス。両者は別のエラーで、同一視しない |
| stdout 空 / JSON 欠落 / 文字化け | 子の終了状態・stderr、出力形式、観測経路と encoding。終了0でも起動時の例外がないか確認し、Windows の短縮一時パスは上記手順で切り分ける |

EDR やコードの欠陥と即断せず、条件変更の根拠がない再試行はしない。観測手段を確認できなければ成功・成功不能のどちらとも断定せず未確認とする。無関係な作業は続け、必須条件の未達は完了にしない。

## 参照

- Codex: [設定](https://developers.openai.com/codex/config-basic)、[承認と sandbox](https://developers.openai.com/codex/agent-approvals-security)、[Windows](https://learn.chatgpt.com/docs/windows/windows-sandbox)
- Claude Code: [sandbox](https://code.claude.com/docs/en/sandboxing)、[Hook](https://code.claude.com/docs/en/hooks)
- PowerShell: [文字コード](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_character_encoding?view=powershell-7.4)、[設定変数](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_preference_variables?view=powershell-5.1)、[エラー処理](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_error_handling?view=powershell-7.6)
