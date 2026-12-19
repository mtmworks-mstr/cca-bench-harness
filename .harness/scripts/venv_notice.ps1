# Notify that the .venv Python is missing (Codex on Windows). Notice only: never blocks, never runs uv sync.
# Usage: powershell -NoProfile -File venv_notice.ps1 <session-start|pre-tool-use>
# Output is ASCII JSON (Japanese text is written as \uXXXX), same as venv_notice.sh codex <event>.
# Excluded from the no-CR test: .gitattributes specifies *.ps1 text eol=crlf.
$EventName = $args[0]
if ($args.Count -ne 1 -or ($EventName -ne 'session-start' -and $EventName -ne 'pre-tool-use')) {
    [Console]::Error.WriteLine('venv_notice.ps1: unsupported arguments: ' + ($args -join ' '))
    exit 1
}

# Repository root: two levels above this script, in C:/work/... form.
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).ProviderPath -replace '\\', '/'

# State A: a .venv Python exists (either layout, regardless of OS). Print nothing.
if ((Test-Path -LiteralPath (Join-Path $root '.venv/bin/python') -PathType Leaf) -or
    (Test-Path -LiteralPath (Join-Path $root '.venv/Scripts/python.exe') -PathType Leaf)) {
    exit 0
}

$bHead = '.venv \u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002Hook \u304c\u52d5\u3044\u3066\u3044\u307e\u305b\u3093\u3002'
$cHead = '.venv \u3068 uv \u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002uv \u3092\u30a4\u30f3\u30b9\u30c8\u30fc\u30eb\u3057\u3066\u304b\u3089\u3001'
$pathMid = ' \u3067 uv --cache-dir '
$pathEnd = '/uv.cache sync \u3092\u5b9f\u884c\u3057\u3066\u304f\u3060\u3055\u3044\u3002'
$noPath = '\u30ea\u30dd\u30b8\u30c8\u30ea\u306e\u30eb\u30fc\u30c8\u3067 uv sync \u3092\u5b9f\u884c\u3057\u3066\u304f\u3060\u3055\u3044\uff08uv \u306e\u30ad\u30e3\u30c3\u30b7\u30e5\u306f\u3001\u30ea\u30dd\u30b8\u30c8\u30ea\u306e\u30eb\u30fc\u30c8\u306e uv.cache \u3092 --cache-dir \u3067\u6307\u5b9a\u3057\u307e\u3059\uff09\u3002'
$suffix = '\u4f5c\u696d\u306e\u524d\u306b\u3001\u5229\u7528\u8005\u306b\u3053\u306e\u72b6\u6cc1\u3092\u4f1d\u3048\u3001\u5229\u7528\u8005\u306e\u8a31\u53ef\u3092\u5f97\u3066\u304b\u3089\u4e0a\u306e `uv ... sync` \u3092\u5b9f\u884c\u3059\u308b\u3053\u3068\uff08\u5229\u7528\u8005\u3068\u5bfe\u8a71\u3067\u304d\u306a\u3044\u5834\u5408\u306f\u5b9f\u884c\u305b\u305a\u3001\u89aa\u306b\u5831\u544a\u3059\u308b\u3053\u3068\uff09'

# Non-ASCII root: omit the path and say "the repository root".
if ($root -cmatch '[^\x20-\x7E]') {
    $pathText = $noPath
} else {
    $escaped = $root.Replace('"', '\"')
    $pathText = $escaped + $pathMid + $escaped + $pathEnd
}

# State B: uv is on PATH. State C: it is not.
if (Get-Command uv -ErrorAction SilentlyContinue) {
    $userText = $bHead + $pathText
} else {
    $userText = $cHead + $pathText
}
$modelText = $userText + $suffix

if ($EventName -eq 'session-start') { $eventKey = 'SessionStart' } else { $eventKey = 'PreToolUse' }
[Console]::Out.Write('{"systemMessage":"' + $userText + '","hookSpecificOutput":{"hookEventName":"' + $eventKey + '","additionalContext":"' + $modelText + '"}}' + "`n")
exit 0
