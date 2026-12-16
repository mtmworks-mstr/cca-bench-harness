#!/usr/bin/env bash
# .venv の Python が無いことを通知する（通知だけ。ツールは止めず、uv sync も実行しない）。
# 使い方: bash venv_notice.sh <claude|codex|antigravity> <session-start|pre-tool-use>
# bash の組込みだけを使う。出力は ASCII の JSON（日本語は \uXXXX）。
LC_ALL=C

case "$1:$2:$#" in
  claude:session-start:2 | claude:pre-tool-use:2 | codex:session-start:2 | codex:pre-tool-use:2 | antigravity:session-start:2) ;;
  *)
    printf 'venv_notice.sh: unsupported arguments: %s\n' "$*" >&2
    exit 1
    ;;
esac
agent="$1"
event="$2"

# リポジトリのルート（このスクリプトの2つ上）。Git Bash では C:/work/... の形にする。
here="${BASH_SOURCE[0]}"
if [[ $OSTYPE == msys* || $OSTYPE == cygwin* ]]; then
  here="${here//\\//}"
fi
[[ $here == */* ]] || here="./$here"
root="$(cd "${here%/*}/../.." 2>/dev/null && if [[ $OSTYPE == msys* || $OSTYPE == cygwin* ]]; then pwd -W; else pwd; fi)" || exit 0

# 状態 A: .venv の Python がある（OS では分けない）。何も出さない。
if [[ -f $root/.venv/bin/python || -f $root/.venv/Scripts/python.exe ]]; then
  exit 0
fi

# 固定部分は json.dumps(..., ensure_ascii=True) で生成した文字列。
B_HEAD='.venv \u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002Hook \u304c\u52d5\u3044\u3066\u3044\u307e\u305b\u3093\u3002'
C_HEAD='.venv \u3068 uv \u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002uv \u3092\u30a4\u30f3\u30b9\u30c8\u30fc\u30eb\u3057\u3066\u304b\u3089\u3001'
PATH_MID=' \u3067 uv --cache-dir '
PATH_END='/uv.cache sync \u3092\u5b9f\u884c\u3057\u3066\u304f\u3060\u3055\u3044\u3002'
NOPATH='\u30ea\u30dd\u30b8\u30c8\u30ea\u306e\u30eb\u30fc\u30c8\u3067 uv sync \u3092\u5b9f\u884c\u3057\u3066\u304f\u3060\u3055\u3044\uff08uv \u306e\u30ad\u30e3\u30c3\u30b7\u30e5\u306f\u3001\u30ea\u30dd\u30b8\u30c8\u30ea\u306e\u30eb\u30fc\u30c8\u306e uv.cache \u3092 --cache-dir \u3067\u6307\u5b9a\u3057\u307e\u3059\uff09\u3002'
SUFFIX='\u4f5c\u696d\u306e\u524d\u306b\u3001\u5229\u7528\u8005\u306b\u3053\u306e\u72b6\u6cc1\u3092\u4f1d\u3048\u3001\u5229\u7528\u8005\u306e\u8a31\u53ef\u3092\u5f97\u3066\u304b\u3089\u4e0a\u306e `uv ... sync` \u3092\u5b9f\u884c\u3059\u308b\u3053\u3068\uff08\u5229\u7528\u8005\u3068\u5bfe\u8a71\u3067\u304d\u306a\u3044\u5834\u5408\u306f\u5b9f\u884c\u305b\u305a\u3001\u89aa\u306b\u5831\u544a\u3059\u308b\u3053\u3068\uff09'

# ルートが ASCII のみなら絶対パスを入れる。それ以外は「リポジトリのルート」と書く。
if [[ $root == *[^\ -~]* ]]; then
  path_text="$NOPATH"
else
  escaped="${root//\\/\\\\}"
  escaped="${escaped//\"/\\\"}"
  path_text="${escaped}${PATH_MID}${escaped}${PATH_END}"
fi

# 状態 B: uv がある。状態 C: uv も無い。
if command -v uv > /dev/null 2>&1; then
  user_text="${B_HEAD}${path_text}"
else
  user_text="${C_HEAD}${path_text}"
fi
model_text="${user_text}${SUFFIX}"

if [[ $agent == antigravity ]]; then
  printf '{"injectSteps":[{"systemMessage":{"systemMessage":"%s"}}]}\n' "$model_text"
else
  if [[ $event == session-start ]]; then
    event_name=SessionStart
  else
    event_name=PreToolUse
  fi
  printf '{"systemMessage":"%s","hookSpecificOutput":{"hookEventName":"%s","additionalContext":"%s"}}\n' "$user_text" "$event_name" "$model_text"
fi
exit 0
