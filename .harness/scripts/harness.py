"""Repository-local harness validation and check runner."""

from __future__ import annotations

import argparse
import ast
import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib
from urllib.parse import quote, unquote
from pathlib import Path, PurePath
from typing import Any, TextIO


ROOT = Path(__file__).resolve().parents[2]
CONFIG = Path(".harness/config/harness.toml")
LOCAL_CONFIG = Path(".harness/config/harness.local.toml")
CLEANUP_CONFIG = Path(".harness/config/cleanup.toml")
CLEANUP_LOCAL_CONFIG = Path(".harness/config/cleanup.local.toml")
CONCAT_CONFIG_KEYS = {
    "search.exclude_dirs", "search.exclude_paths", "structure.markdown_dirs",
    "structure.required_files", "structure.skills", "structure.support_skills",
    "structure.codex.required_files", "structure.claude.required_files",
    "structure.claude.wrapper_skills", "structure.antigravity.required_files",
    "structure.shared_content.files", "checks.commands",
}
PROTECTED_CONFIG_KEYS = {
    "structure.claude.read_only_roles",
    "structure.antigravity.read_only_roles",
    "structure.shared_content.forbidden",
}
# cleanup.toml の [cleanup]（ログの保持期間つき削除）。cleanup.local.toml で変えられるのは保持の値だけ（K19）。
CLEANUP_MAX_TIME_BUDGET = 8  # SessionStart Hook の timeout（10 秒）より短くする
CLEANUP_KEYS = {"enabled", "default_days", "interval_hours", "time_budget_seconds", "targets"}
CLEANUP_LOCAL_KEYS = {"enabled", "default_days", "interval_hours", "time_budget_seconds"}
CLEANUP_TARGET_KEYS = {
    "path", "pattern", "days", "enabled", "exclude", "keep_latest", "time_basis",
    "group_regex", "unit_lock", "orphan_unless_exists", "prune_empty_parents",
}
CLEANUP_LOCAL_TARGET_KEYS = {"days", "enabled", "keep_latest"}
CODEX_CONFIG = Path(".codex/config.toml")
LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
SKILL_NAME = re.compile(r"[a-z][a-z0-9-]*\Z")
MEMORY_DIR = ".harness/state/memory"
MEMORY_STATE = re.compile(r"^(-\s*)?状態\s*[：:]")
MEMORY_TARGET = re.compile(r"^-\s*反映先\s*[：:]")
MEMORY_RECURRENCE = re.compile(r"^-\s*再発\s*[：:]")
MEMORY_ACTIVE = ("有効", "見直し必要")
MEMORY_KINDS = ("判断の誤り", "作業の誤り", "効率の悪さ", "成功の手順", "暗黙知")
MEMORY_H1 = re.compile(r"^# +(\S.*?)\s*$")
# 「関連 Skill」行は「関連 Skill:」「関連Skill：」「関連 Skill：」の3通りがある。
MEMORY_SKILL_LINE = re.compile(r"^\s*(?:-\s*)?関連\s*Skill\s*[：:](.*)$")
# 「今回の観測は」「関連：」以降に添えたリンクは、関連 Skill ではない。
MEMORY_SKILL_CUT = re.compile(r"今回の観測は|関連\s*[：:]")
MEMORY_SKILL_LINK = re.compile(r"\]\([^)]*\.agents/skills/([^/)\s]+)/SKILL\.md[^)]*\)")
LINK_LABEL = re.compile(r"\[([^\]]*)\]\([^)]*\)")
# 生成器の版。出力の形を変えたら上げる（指紋に含まれ、全生成物が作り直される）。
MEMORY_GENERATOR_VERSION = "1"
MEMORY_BUILD_STATE = ".build-state.json"
MEMORY_LOCK = ".harness/state/memory/context/memory-build.lock"
# 索引が上限を超えたときの注入が収まるかの目安（上限10000字から前置きの概算を引いた値）。実際の切り詰めは Hook が行う。
MEMORY_WARN_BUDGET = 7500
ANTIGRAVITY_PRETOOL_COMMAND = "uv run --no-cache --project .. --locked --no-sync --offline python -X utf8 hooks/pretool_guard.py"
ANTIGRAVITY_MEMORY_COMMAND = "uv run --no-cache --project .. --locked --no-sync --offline python -X utf8 hooks/memory_context.py"
ANTIGRAVITY_GUARD_TOOLS = ("read_file", "edit_file", "write_file", "run_command")
ANTIGRAVITY_MEMORY_EVENTS = ("SessionStart", "PreInvocation", "Stop")


class HarnessError(Exception):
    """An actionable configuration or structure error."""


def repo_path(root: Path, relative: str) -> Path:
    """Resolve a configured path while keeping it inside the repository."""
    if not relative or Path(relative).is_absolute() or PurePath(relative).anchor:
        raise HarnessError(f"相対パスを指定してください: {relative!r}")
    base = root.resolve()
    path = (base / relative).resolve()
    if not path.is_relative_to(base):
        raise HarnessError(f"リポジトリ外のパスは使えません: {relative}")
    return path


def _table(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise HarnessError(f"{label} は TOML テーブルにしてください")
    return value


def _positive_int(value: Any, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise HarnessError(f"{label} は正の整数にしてください")
    return value


def _strings(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or not value or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise HarnessError(f"{label} は空でない文字列の配列にしてください")
    return value


def _optional_strings(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    return _strings(value, label)


def _load_environment_config(root: Path, structure: dict[str, Any]) -> None:
    """Validate the optional per-environment settings of [structure]."""
    environments = _optional_strings(structure.get("environments"), "structure.environments")
    for name in environments:
        if not SKILL_NAME.fullmatch(name):
            raise HarnessError(f"実行環境名は小文字・数字・ハイフンで指定してください: {name}")
    for name in environments:
        if name not in structure:
            continue
        table = _table(structure[name], f"[structure.{name}]")
        for relative in _optional_strings(table.get("required_files"), f"structure.{name}.required_files"):
            repo_path(root, relative)
        _optional_strings(table.get("read_only_roles"), f"structure.{name}.read_only_roles")
        for skill in _optional_strings(table.get("wrapper_skills"), f"structure.{name}.wrapper_skills"):
            if not SKILL_NAME.fullmatch(skill):
                raise HarnessError(f"Skill 名は小文字・数字・ハイフンで指定してください: {skill}")
    shared = structure.get("shared_content")
    if shared is not None:
        shared = _table(shared, "[structure.shared_content]")
        for pattern in _strings(shared.get("files"), "structure.shared_content.files"):
            if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
                raise HarnessError(f"structure.shared_content.files にリポジトリ外のパスは指定できません: {pattern}")
        _strings(shared.get("forbidden"), "structure.shared_content.forbidden")


def _bool(value: Any, label: str) -> bool:
    if type(value) is not bool:
        raise HarnessError(f"{label} は true か false にしてください")
    return value


def _relative_pattern(value: Any, label: str) -> str:
    """A non-empty relative path or pattern that never leaves its base through '..'."""
    if not isinstance(value, str) or not value.strip():
        raise HarnessError(f"{label} は空でない文字列にしてください")
    if Path(value).is_absolute() or PurePath(value).anchor or value.startswith(("/", "\\")):
        raise HarnessError(f"{label} は相対パスにしてください: {value!r}")
    if ".." in value.replace("\\", "/").split("/"):
        raise HarnessError(f"{label} に '..' は使えません: {value!r}")
    return value


def _merge_cleanup_local(base: dict[str, Any], local: dict[str, Any]) -> None:
    """Apply cleanup.local.toml to [cleanup]: only retention values may change (K19)."""
    for key, value in local.items():
        name = f"cleanup.{key}"
        if key in CLEANUP_LOCAL_KEYS:
            base[key] = value
        elif key == "targets":
            targets = base.get("targets")
            if not isinstance(value, dict) or not isinstance(targets, dict):
                raise HarnessError(f"{name} は配備元に定義された対象のテーブルにしてください")
            for target_name, overrides in value.items():
                target = targets.get(target_name)
                label = f"{name}.{target_name}"
                if not isinstance(target, dict):
                    raise HarnessError(f"{label} は新しい対象を追加できません（配備元の対象だけ変更できます）")
                if not isinstance(overrides, dict):
                    raise HarnessError(f"{label} は TOML テーブルにしてください")
                for option, option_value in overrides.items():
                    if option not in CLEANUP_LOCAL_TARGET_KEYS:
                        raise HarnessError(f"{label}.{option} はローカル設定で変更できません")
                    target[option] = option_value
        else:
            raise HarnessError(f"{name} はローカル設定で変更できません")


def _load_cleanup_config(cleanup: Any) -> None:
    """Validate the optional [cleanup] section (log retention)."""
    cleanup = _table(cleanup, "[cleanup]")
    unknown = sorted(set(cleanup) - CLEANUP_KEYS)
    if unknown:
        raise HarnessError(f"cleanup に未知のキーがあります: {', '.join(unknown)}")
    _bool(cleanup.get("enabled"), "cleanup.enabled")
    for key in ("default_days", "interval_hours", "time_budget_seconds"):
        _positive_int(cleanup.get(key), f"cleanup.{key}")
    if cleanup["time_budget_seconds"] > CLEANUP_MAX_TIME_BUDGET:
        raise HarnessError(
            f"cleanup.time_budget_seconds は {CLEANUP_MAX_TIME_BUDGET} 以下で指定してください（Hook の timeout 10 秒より短くします）"
        )
    targets = _table(cleanup.get("targets"), "[cleanup.targets]")
    if not targets:
        raise HarnessError("[cleanup.targets.<名前>] を1つ以上設定してください")
    for name, item in targets.items():
        label = f"cleanup.targets.{name}"
        if not SKILL_NAME.fullmatch(name):
            raise HarnessError(f"{label} の対象名は小文字・数字・ハイフンで指定してください")
        target = _table(item, f"[{label}]")
        unknown = sorted(set(target) - CLEANUP_TARGET_KEYS)
        if unknown:
            raise HarnessError(f"{label} に未知のキーがあります: {', '.join(unknown)}")
        for key in ("path", "pattern"):
            if key not in target:
                raise HarnessError(f"{label}.{key} は必須です")
            _relative_pattern(target[key], f"{label}.{key}")
        if "days" in target:
            _positive_int(target["days"], f"{label}.days")
        if "enabled" in target:
            _bool(target["enabled"], f"{label}.enabled")
        if "keep_latest" in target:
            _positive_int(target["keep_latest"], f"{label}.keep_latest")
        if "prune_empty_parents" in target:
            _positive_int(target["prune_empty_parents"], f"{label}.prune_empty_parents")
        if "exclude" in target:
            _strings(target["exclude"], f"{label}.exclude")
        if "time_basis" in target and target["time_basis"] != "self":
            raise HarnessError(f'{label}.time_basis は "self" だけ指定できます')
        if "group_regex" in target:
            pattern = target["group_regex"]
            if not isinstance(pattern, str) or not pattern:
                raise HarnessError(f"{label}.group_regex は空でない文字列にしてください")
            try:
                compiled = re.compile(pattern)
            except re.error as exc:
                raise HarnessError(f"{label}.group_regex を正規表現として読めません: {exc}") from exc
            if compiled.groups < 1:
                raise HarnessError(f"{label}.group_regex にはキーを取る括弧のグループが1つ以上必要です")
        if "unit_lock" in target:
            _relative_pattern(target["unit_lock"], f"{label}.unit_lock")
        if "orphan_unless_exists" in target:
            orphan = _relative_pattern(target["orphan_unless_exists"], f"{label}.orphan_unless_exists")
            if "{stem}" not in orphan:
                raise HarnessError(f"{label}.orphan_unless_exists には {{stem}} を含めてください")


def _merge_local_config(base: dict[str, Any], local: dict[str, Any], prefix: str = "") -> None:
    for key, value in local.items():
        name = f"{prefix}.{key}" if prefix else key
        if name in PROTECTED_CONFIG_KEYS:
            raise HarnessError(f"{name} はローカル設定で変更できません")
        if name == "cleanup":
            raise HarnessError(f"[cleanup] は harness.local.toml に書けません。{CLEANUP_LOCAL_CONFIG.as_posix()} に書いてください")
        elif name == "structure.environments":
            original = base.get(key)
            if (not isinstance(original, list) or not isinstance(value, list) or not value
                    or not all(isinstance(item, str) and item in original for item in value)):
                raise HarnessError(f"{name} は配備元の空でない部分集合にしてください")
            base[key] = value
        elif name in CONCAT_CONFIG_KEYS:
            original = base.get(key, [])
            if not isinstance(original, list) or not isinstance(value, list):
                raise HarnessError(f"{name} は配列にしてください")
            base[key] = original + value
        elif isinstance(value, dict):
            target = base.get(key)
            if not isinstance(target, dict):
                target = {}
                base[key] = target
            _merge_local_config(target, value, name)
        else:
            base[key] = value


def load_config(root: Path = ROOT) -> dict[str, Any]:
    path = root / CONFIG
    try:
        with path.open("rb") as stream:
            config = tomllib.load(stream)
    except FileNotFoundError as exc:
        raise HarnessError(f"設定ファイルがありません: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise HarnessError(f"TOML の構文を修正してください: {exc}") from exc

    local_path = root / LOCAL_CONFIG
    try:
        with local_path.open("rb") as stream:
            local = tomllib.load(stream)
    except FileNotFoundError:
        pass
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise HarnessError(f"ローカル設定を読めません: {local_path}: {exc}") from exc
    else:
        _merge_local_config(config, local)

    search = _table(config.get("search"), "[search]")
    _strings(search.get("include"), "search.include")
    _strings(search.get("exclude_dirs"), "search.exclude_dirs")
    exclude_paths = search.get("exclude_paths", [])
    if not isinstance(exclude_paths, list) or any(
        not isinstance(item, str) or not item.strip() for item in exclude_paths
    ):
        raise HarnessError("search.exclude_paths は相対パス文字列の配列にしてください")
    normalized_paths = [repo_path(root, relative).relative_to(root.resolve()).as_posix() for relative in exclude_paths]
    if "." in normalized_paths:
        raise HarnessError("search.exclude_paths にリポジトリのルートは指定できません")
    search["exclude_paths"] = normalized_paths
    for key in ("max_files", "max_file_bytes", "context_lines", "max_output_chars"):
        _positive_int(search.get(key), f"search.{key}")

    structure = _table(config.get("structure"), "[structure]")
    markdown_dirs = structure.get("markdown_dirs")
    if not isinstance(markdown_dirs, list) or any(
        not isinstance(item, str) or not item.strip() for item in markdown_dirs
    ):
        raise HarnessError("structure.markdown_dirs は空でない相対パス文字列の配列にしてください")
    structure["markdown_dirs"] = []
    for relative in markdown_dirs:
        path = repo_path(root, relative)
        if path == root.resolve():
            raise HarnessError(f"structure.markdown_dirs にリポジトリのルートは指定できません: {relative}")
        structure["markdown_dirs"].append(path.relative_to(root.resolve()).as_posix())
    for relative in _strings(structure.get("required_files"), "structure.required_files"):
        repo_path(root, relative)
    for name in _strings(structure.get("skills"), "structure.skills"):
        if not SKILL_NAME.fullmatch(name):
            raise HarnessError(f"Skill 名は小文字・数字・ハイフンで指定してください: {name}")
    # 役割を持たず、SKILL.md と references だけを検査する Skill。キーの欠落は空として扱う。
    support_skills = _optional_strings(structure.get("support_skills"), "structure.support_skills")
    for name in support_skills:
        if not SKILL_NAME.fullmatch(name):
            raise HarnessError(f"Skill 名は小文字・数字・ハイフンで指定してください: {name}")
        if name in structure["skills"]:
            raise HarnessError(f"structure.support_skills は structure.skills と重複できません: {name}")
    if len(set(support_skills)) != len(support_skills):
        raise HarnessError("structure.support_skills に重複があります")
    _load_environment_config(root, structure)

    checks = _table(config.get("checks"), "[checks]")
    _positive_int(checks.get("timeout_seconds"), "checks.timeout_seconds")
    _positive_int(checks.get("max_output_chars"), "checks.max_output_chars")
    log_dir = checks.get("log_dir")
    if not isinstance(log_dir, str):
        raise HarnessError("checks.log_dir は相対パスにしてください")
    repo_path(root, log_dir)
    commands = checks.get("commands")
    if not isinstance(commands, list) or not commands:
        raise HarnessError("[[checks.commands]] を1つ以上設定してください")
    seen: set[str] = set()
    for index, item in enumerate(commands, 1):
        command = _table(item, f"checks.commands #{index}")
        name = command.get("name")
        if not isinstance(name, str) or not SKILL_NAME.fullmatch(name):
            raise HarnessError(f"checks.commands #{index} の name が不正です")
        if name in seen:
            raise HarnessError(f"検査名が重複しています: {name}")
        seen.add(name)
        _strings(command.get("argv"), f"checks.commands.{name}.argv")
    return config


def load_cleanup_config(root: Path = ROOT) -> dict[str, Any]:
    """Read cleanup.toml (+ optional cleanup.local.toml), validate it and return its [cleanup] table."""
    path = root / CLEANUP_CONFIG
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except FileNotFoundError as exc:
        raise HarnessError(f"設定ファイルがありません: {path}") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise HarnessError(f"TOML の構文を修正してください: {path}: {exc}") from exc
    unknown = sorted(set(data) - {"cleanup"})
    if unknown:
        raise HarnessError(f"{CLEANUP_CONFIG.name} に [cleanup] 以外のテーブルは置けません: {', '.join(unknown)}")
    if "cleanup" not in data:
        raise HarnessError(f"{CLEANUP_CONFIG.name} に [cleanup] がありません")
    cleanup = _table(data["cleanup"], "[cleanup]")

    local_path = root / CLEANUP_LOCAL_CONFIG
    try:
        with local_path.open("rb") as stream:
            local = tomllib.load(stream)
    except FileNotFoundError:
        pass
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise HarnessError(f"ローカル設定を読めません: {local_path}: {exc}") from exc
    else:
        unknown = sorted(set(local) - {"cleanup"})
        if unknown:
            raise HarnessError(f"{CLEANUP_LOCAL_CONFIG.name} に [cleanup] 以外のテーブルは置けません: {', '.join(unknown)}")
        if "cleanup" in local:
            _merge_cleanup_local(cleanup, _table(local["cleanup"], "[cleanup]"))
    _load_cleanup_config(cleanup)
    return cleanup


def _environment_required_files(structure: dict[str, Any], env: str) -> list[str]:
    """Combine explicit requirements with Claude wrapper paths, without duplicates."""
    table = structure.get(env, {})
    files = list(table.get("required_files", []))
    if env == "claude":
        files.extend(f".claude/skills/{name}/SKILL.md" for name in table.get("wrapper_skills", []))
    return list(dict.fromkeys(files))


def _checked_skills(structure: dict[str, Any]) -> list[str]:
    """Skills whose SKILL.md and references are inspected: role skills plus support_skills."""
    return list(dict.fromkeys([*structure["skills"], *structure.get("support_skills", [])]))


def _markdown_files(root: Path, config: dict[str, Any]) -> list[Path]:
    files = [
        repo_path(root, relative)
        for relative in config["structure"]["required_files"]
        if Path(relative).suffix.lower() == ".md"
    ]
    for directory in config["structure"]["markdown_dirs"]:
        files.extend(repo_path(root, directory).rglob("*.md"))
    for name in _checked_skills(config["structure"]):
        files.append(root / ".agents/skills" / name / "SKILL.md")
        files.extend(sorted((root / ".agents/skills" / name / "references").glob("*.md")))
    for env in config["structure"].get("environments", []):
        files.extend(
            repo_path(root, relative)
            for relative in _environment_required_files(config["structure"], env)
            if Path(relative).suffix.lower() == ".md"
        )
    files.extend(sorted(root.glob(".claude/agents/*.md")))
    files.extend(sorted(root.glob(".agents/agents/*.md")))
    return list(dict.fromkeys(files))


def _outside_fences(content: str):
    """Yield lines outside Markdown fenced code blocks."""
    fence = ""
    for line in content.splitlines():
        opened = FENCE.match(line)
        if fence:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence) and not line.strip().strip(fence[0]):
                fence = ""
            continue
        if opened:
            fence = opened.group(1)
            continue
        yield line


def _heading_slugs(path: Path) -> set[str]:
    """Return GitHub-style anchors of the ATX headings outside code fences."""
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    for line in _outside_fences(path.read_text(encoding="utf-8-sig")):
        heading = HEADING.match(line)
        if not heading:
            continue
        text = re.sub(r"[ \t]+#+$", "", heading.group(1))
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("`", "")
        slug = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
        number = counts.get(slug, 0)
        counts[slug] = number + 1
        slugs.add(slug if number == 0 else f"{slug}-{number}")
    return slugs


def _frontmatter(path: Path) -> dict[str, str] | None:
    """Return the simple ``key: value`` frontmatter of a Markdown file, or None."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    return {key.strip(): value.strip() for key, _, value in (line.partition(":") for line in lines[1:end]) if _}


def _antigravity_frontmatter(path: Path) -> dict[str, str] | None:
    """Return ``key: value`` frontmatter of an Antigravity agent file, ignoring blank and comment lines."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    result: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if sep:
            result[key.strip()] = value.strip()
    return result


def _parse_inline_list(raw: str) -> list[str] | None:
    """Parse a YAML-style inline list like ``[a, b]``, or return None on syntax errors."""
    text = raw.strip()
    if not (text.startswith("[") and text.endswith("]")):
        return None
    inner = text[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    for part in inner.split(","):
        item = part.strip()
        if not item:
            return None
        if len(item) >= 2 and item[0] == item[-1] and item[0] in ("'", '"'):
            item = item[1:-1]
            if not item.strip():
                return None
        elif item[0] in ("'", '"') or item[-1] in ("'", '"'):
            return None
        items.append(item)
    return items


def _environments(structure: dict[str, Any], requested: list[str] | None) -> list[str]:
    configured = list(structure.get("environments", []))
    if requested is None:
        return configured
    unknown = [name for name in requested if name not in configured]
    if unknown:
        raise HarnessError(f"設定にない実行環境です: {', '.join(unknown)}（設定済み: {', '.join(configured) or 'なし'}）")
    return list(requested)


def validate_environment_files(root: Path, structure: dict[str, Any], selected: list[str]) -> list[str]:
    """Check per-environment required files and the launch procedure of each role Skill."""
    problems: list[str] = []
    configured = structure.get("environments", [])
    for env in selected:
        for relative in _environment_required_files(structure, env):
            if not repo_path(root, relative).is_file():
                problems.append(f"必要なファイルがありません（{env}）: {relative}")
        for name in structure["skills"]:
            launch = root / ".agents/skills" / name / "references" / f"launch-{env}.md"
            if not launch.is_file():
                problems.append(f"起動手順がありません（{env}）: {launch.relative_to(root)}")
    for name in structure["skills"]:
        skill = root / ".agents/skills" / name / "SKILL.md"
        if not skill.is_file():
            continue
        text = skill.read_text(encoding="utf-8-sig")
        for env in configured:
            if f"launch-{env}.md" not in text:
                problems.append(f"Skill が起動手順 launch-{env}.md を案内していません: {skill.relative_to(root)}")
    return problems


WRAPPER_BODY_LIMIT = 400


def validate_claude_wrappers(root: Path, names: list[str]) -> list[str]:
    """Check that each .claude/skills wrapper mirrors its source Skill and holds no procedure."""
    problems: list[str] = []
    for name in names:
        wrapper = root / ".claude/skills" / name / "SKILL.md"
        source = root / ".agents/skills" / name / "SKILL.md"
        label = wrapper.relative_to(root).as_posix()
        source_label = source.relative_to(root).as_posix()
        if not wrapper.is_file():
            problems.append(f"Claude 用の Skill ラッパーがありません: {label}")
            continue
        if not source.is_file():
            problems.append(f"ラッパーの正本がありません: {source_label}（ラッパー: {label}）")
            continue
        meta = _frontmatter(wrapper)
        original = _frontmatter(source)
        if meta is None or original is None:
            problems.append(f"frontmatter がありません: {label if meta is None else source_label}")
            continue
        for field in ("name", "description"):
            if meta.get(field) != original.get(field):
                problems.append(
                    f"ラッパーの {field} が正本と一致しません。正本 {source_label} を基準に {label} を直してください"
                    f"（正本を変えた場合はラッパーも同時に直す）"
                )
        text = wrapper.read_text(encoding="utf-8-sig")
        body = text.split("\n---\n", 1)[1] if text.startswith("---\n") and "\n---\n" in text else ""
        if f"../../../{source_label}" not in body:
            problems.append(f"ラッパーに正本へのリンク（../../../{source_label}）がありません: {label}")
        if len(body.strip()) > WRAPPER_BODY_LIMIT:
            problems.append(f"ラッパーの本文が長すぎます。手順は正本に置き、リンクだけにしてください: {label}")
    return problems


def validate_claude(root: Path, structure: dict[str, Any]) -> list[str]:
    """Check Claude Code role definitions and project settings."""
    problems: list[str] = []
    read_only = structure.get("claude", {}).get("read_only_roles", [])
    roles = [name.removeprefix("delegate-") for name in structure["skills"]]
    for role in read_only:
        if role not in roles:
            problems.append(f"read_only_roles に未知の役割があります: {role}")
    for name in structure["skills"]:
        role = name.removeprefix("delegate-")
        path = root / ".claude/agents" / f"{role}.md"
        label = path.relative_to(root).as_posix()
        if not path.is_file():
            problems.append(f"Claude の役割定義がありません: {label}")
            continue
        meta = _frontmatter(path)
        if meta is None:
            problems.append(f"frontmatter がありません: {label}")
            continue
        if meta.get("name") != role:
            problems.append(f"Claude の役割名がファイル名と一致しません: {label}")
        for field in ("description", "model", "effort"):
            if not meta.get(field):
                problems.append(f"Claude の役割 {role} の {field} がありません: {label}")
        denied = {item.strip() for item in meta.get("disallowedTools", "").split(",")}
        if "Agent" not in denied:
            problems.append(f"Claude の役割 {role} は追加の委譲を防ぐため disallowedTools に Agent が必要です: {label}")
        if role in read_only:
            if not {"Write", "Edit"} <= denied:
                problems.append(f"読み取り専用の役割 {role} は disallowedTools に Write と Edit が必要です: {label}")
        text = path.read_text(encoding="utf-8-sig")
        if f".agents/skills/{name}/SKILL.md" not in text:
            problems.append(f"Claude の役割 {role} が共通 Skill を案内していません: {label}")

    problems.extend(validate_claude_wrappers(root, structure.get("claude", {}).get("wrapper_skills", [])))

    settings = root / ".claude/settings.json"
    if settings.is_file():
        try:
            data = json.loads(settings.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"Claude の設定を読めません: .claude/settings.json: {exc}")
        else:
            permissions = data.get("permissions", {}) if isinstance(data, dict) else None
            if not isinstance(permissions, dict):
                problems.append("Claude の設定の permissions はオブジェクトにしてください: .claude/settings.json")
            else:
                for key in ("allow", "ask", "deny"):
                    value = permissions.get(key, [])
                    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                        problems.append(f"Claude の設定の permissions.{key} は文字列の配列にしてください: .claude/settings.json")
            problems.extend(validate_claude_hooks(root, data, read_only))
    return problems


CLAUDE_HISTORY_HOOKS = ("SubagentStop", "UserPromptSubmit")
CLAUDE_COMPACT_HOOKS = ("PreCompact", "PostCompact", "SessionStart", "UserPromptSubmit")
CLAUDE_HOOK_FILE = re.compile(r'"\$root/(\.claude/hooks/[^"]+)"')


def _claude_hook_groups(hooks: dict[str, Any], event: str) -> list[dict[str, Any]]:
    groups = hooks.get(event)
    return [group for group in groups if isinstance(group, dict)] if isinstance(groups, list) else []


def _check_claude_hook_items(root: Path, event: str, items: list[dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    for item in items:
        if item.get("shell") != "bash":
            problems.append(f'Claude の {event} Hook に "shell": "bash" が必要です: .claude/settings.json')
        found = CLAUDE_HOOK_FILE.findall(item["command"])
        if not found:
            problems.append(f'Claude の {event} Hook の command が "$root/.claude/hooks/..." を参照していません: .claude/settings.json')
        for relative in found:
            if not (root / relative).is_file():
                problems.append(f"Claude の {event} Hook が参照する実行ファイルがありません: {relative}")
    return problems


def validate_claude_hooks(root: Path, data: Any, read_only_roles: list[str] | None = None) -> list[str]:
    """Check the history, compact-plus and PreToolUse guard hooks (explicit bash shell, existing scripts)."""
    problems: list[str] = []
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return ["Claude の設定に hooks がありません: .claude/settings.json"]
    for script, label, events in (("subagent_history.py", "履歴", CLAUDE_HISTORY_HOOKS),
                                  ("compact_plus.py", "compact-plus", CLAUDE_COMPACT_HOOKS)):
        for event in events:
            groups = _claude_hook_groups(hooks, event)
            matching: list[dict[str, Any]] = []
            for group in groups:
                inner = group.get("hooks")
                if not isinstance(inner, list):
                    continue
                found = [item for item in inner if isinstance(item, dict) and item.get("type") == "command"
                         and isinstance(item.get("command"), str) and script in item["command"]]
                if event == "SessionStart" and script == "compact_plus.py":
                    if found and group.get("matcher") != "compact":
                        problems.append('Claude の SessionStart の compact-plus Hook は matcher "compact" が必要です: .claude/settings.json')
                matching.extend(found)
            if not matching:
                problems.append(f"Claude の設定に {event} の{label} Hook がありません: .claude/settings.json")
                continue
            problems.extend(_check_claude_hook_items(root, event, matching))
    problems.extend(_validate_claude_pretool_guard(root, hooks, read_only_roles))
    return problems


def _guard_constant(source: str, name: str) -> list[str] | None:
    """Read a top-level tuple/list of strings assigned in the guard script, without importing it."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            try:
                value = ast.literal_eval(node.value)
            except ValueError:
                return None
            if isinstance(value, (tuple, list)) and all(isinstance(item, str) for item in value):
                return list(value)
    return None


def _validate_guard_rules(path: Path, env_label: str, *, root: Path | None = None) -> list[str]:
    """Validate the schema of a PreToolUse guard_rules.json file."""
    display = path.relative_to(root).as_posix() if root is not None else path.as_posix()
    if not path.is_file():
        return [f"{env_label} の PreToolUse Hook の規則ファイルがありません: {display}"]
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
            raise ValueError("rules は配列にしてください")
        for entry in data["rules"]:
            if not isinstance(entry, dict) or entry.get("decision") not in ("prompt", "forbidden"):
                raise ValueError("invalid decision")
            pattern = entry.get("pattern")
            if not isinstance(pattern, list) or not pattern or any(
                not (isinstance(part, str) or isinstance(part, list) and part and all(isinstance(token, str) for token in part))
                for part in pattern
            ):
                raise ValueError("invalid pattern")
    except (OSError, ValueError) as exc:
        return [f"{env_label} の PreToolUse Hook の規則ファイルが不正です: {display}: {exc}"]
    return []


def _validate_claude_pretool_guard(root: Path, hooks: dict[str, Any], read_only_roles: list[str] | None) -> list[str]:
    """Check PreToolUse registration of pretool_guard.py and its consistency with the configuration."""
    problems: list[str] = []
    matching: list[dict[str, Any]] = []
    matchers: set[str] = set()
    for group in _claude_hook_groups(hooks, "PreToolUse"):
        inner = group.get("hooks")
        found = [item for item in inner if isinstance(item, dict) and any(
            "pretool_guard.py" in str(item.get(key, "")) for key in ("command", "commandWindows")
        )] if isinstance(inner, list) else []
        if found:
            matchers.update(str(group.get("matcher", "")).split("|"))
        matching.extend(found)
    if not matching:
        return ["Claude の設定に PreToolUse の権限制御 Hook がありません: .claude/settings.json"]
    problems.extend(_check_claude_hook_items(root, "PreToolUse", matching))
    if len(matching) != 1:
        problems.append("Claude pretool guard: expected one PreToolUse guard registration")
    for item in matching:
        if item.get("type") != "command" or item.get("async", False) is not False or item.get("asyncRewake", False) is not False or type(item.get("timeout")) is not int or item["timeout"] != 10:
            problems.append("Claude pretool guard: expected synchronous command with timeout 10")
        command = item.get("command")
        pattern = re.escape(".claude/hooks/pretool_guard.py") + r"(?=['\"\s)]|$)"
        if not isinstance(command, str) or not re.search(pattern, command) or not re.search(r"\bpython\b", command):
            problems.append("Claude pretool guard: command must launch .claude/hooks/pretool_guard.py")
    if not {"Bash", "PowerShell"} <= matchers:
        problems.append("Claude pretool guard: incorrect PreToolUse matcher")
    script = root / ".claude/hooks/pretool_guard.py"
    if not script.is_file():
        return problems
    source = script.read_text(encoding="utf-8-sig")
    watched = _guard_constant(source, "WATCHED_TOOLS")
    if watched is None:
        problems.append("pretool_guard.py に WATCHED_TOOLS がありません: .claude/hooks/pretool_guard.py")
    else:
        missing = sorted(set(watched) - matchers)
        if missing:
            problems.append(f"Claude の PreToolUse の matcher に不足するツールがあります: {', '.join(missing)}")
    if read_only_roles is not None:
        roles = _guard_constant(source, "READ_ONLY_ROLES")
        if roles is None or sorted(roles) != sorted(read_only_roles):
            problems.append(f"pretool_guard.py の READ_ONLY_ROLES が harness.toml の read_only_roles と一致しません: {roles} / {read_only_roles}")
    problems.extend(_validate_guard_rules(root / ".claude/hooks/guard_rules.json", "Claude", root=root))
    return problems


def validate_antigravity(root: Path, structure: dict[str, Any]) -> list[str]:
    """Check Antigravity role definitions and project hook settings."""
    problems: list[str] = []
    read_only = structure.get("antigravity", {}).get("read_only_roles", [])
    roles = [name.removeprefix("delegate-") for name in structure["skills"]]
    for role in read_only:
        if role not in roles:
            problems.append(f"Antigravity の read_only_roles に未知の役割があります: {role}")
    for name in structure["skills"]:
        role = name.removeprefix("delegate-")
        path = root / ".agents/agents" / f"{role}.md"
        label = path.relative_to(root).as_posix()
        if not path.is_file():
            problems.append(f"Antigravity の役割定義がありません: {label}")
            continue
        meta = _antigravity_frontmatter(path)
        if meta is None:
            problems.append(f"frontmatter がありません: {label}")
            continue
        if meta.get("name") != role:
            problems.append(f"Antigravity の役割名がファイル名と一致しません: {label}")
        for field_name in ("description", "model"):
            if not meta.get(field_name):
                problems.append(f"Antigravity の役割 {role} の {field_name} がありません: {label}")
        if meta.get("subagent") != "true":
            problems.append(f"Antigravity の役割 {role} は subagent: true が必要です: {label}")
        if meta.get("mainAgent") != "false":
            problems.append(f"Antigravity の役割 {role} は mainAgent: false が必要です: {label}")
        tools = _parse_inline_list(meta.get("tools", ""))
        if not tools:
            problems.append(f"Antigravity の役割 {role} の tools が不正または空です: {label}")
        else:
            if "invoke_subagent" in tools:
                problems.append(
                    f"Antigravity の役割 {role} は追加の委譲を防ぐため tools に invoke_subagent を含められません: {label}"
                )
            if role in read_only:
                forbidden = [tool for tool in ("edit_file", "write_file") if tool in tools]
                if forbidden:
                    problems.append(
                        f"読み取り専用の役割 {role} は tools に {', '.join(forbidden)} を含められません: {label}"
                    )
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        end = lines.index("---", 1)
        body = "\n".join(lines[end + 1 :])
        if f"../skills/{name}/SKILL.md" not in body:
            problems.append(
                f"Antigravity の役割 {role} が共通 Skill（../skills/{name}/SKILL.md）を案内していません: {label}"
            )

    hooks_path = root / ".agents/hooks.json"
    if hooks_path.is_file():
        try:
            data = json.loads(hooks_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"Antigravity の設定を読めません: .agents/hooks.json: {exc}")
        else:
            pretool_guard = data.get("pretool-guard") if isinstance(data, dict) else None
            if not isinstance(pretool_guard, dict):
                problems.append("Antigravity の設定に pretool-guard がありません: .agents/hooks.json")
            else:
                groups = pretool_guard.get("PreToolUse")
                matching: list[dict[str, Any]] = []
                matchers: set[str] = set()
                for group in groups if isinstance(groups, list) else []:
                    if not isinstance(group, dict):
                        continue
                    inner = group.get("hooks")
                    found = [
                        item for item in inner
                        if isinstance(item, dict) and "pretool_guard.py" in str(item.get("command", ""))
                    ] if isinstance(inner, list) else []
                    if found:
                        matcher_raw = group.get("matcher", "")
                        if isinstance(matcher_raw, str):
                            matchers.update(m.strip() for m in matcher_raw.split("|") if m.strip())
                    matching.extend(found)
                if not matching:
                    problems.append("Antigravity の設定に PreToolUse の権限制御 Hook がありません: .agents/hooks.json")
                else:
                    if len(matching) != 1:
                        problems.append("Antigravity pretool guard: expected one PreToolUse guard registration")
                    for item in matching:
                        if item.get("type") != "command" or type(item.get("timeout")) is not int or item["timeout"] != 10:
                            problems.append("Antigravity pretool guard: expected command with timeout 10")
                        if item.get("command") != ANTIGRAVITY_PRETOOL_COMMAND:
                            problems.append(
                                "Antigravity pretool guard: command must launch hooks/pretool_guard.py with --no-cache"
                            )
                    if not set(ANTIGRAVITY_GUARD_TOOLS) <= matchers:
                        missing_tools = sorted(set(ANTIGRAVITY_GUARD_TOOLS) - matchers)
                        problems.append(
                            f"Antigravity pretool guard: PreToolUse matcher missing {', '.join(missing_tools)}"
                        )
        if not (root / ".agents/hooks/pretool_guard.py").is_file():
            problems.append(
                "Antigravity の PreToolUse Hook が参照する実行ファイルがありません: .agents/hooks/pretool_guard.py"
            )
        problems.extend(_validate_guard_rules(root / ".agents/hooks/guard_rules.json", "Antigravity", root=root))
    return problems


def validate_shared_content(root: Path, structure: dict[str, Any]) -> list[str]:
    """Reject environment-specific terms in files that both environments read."""
    shared = structure.get("shared_content")
    if not shared:
        return []
    problems: list[str] = []
    for pattern in shared["files"]:
        matches = sorted(path for path in root.glob(pattern) if path.is_file())
        if not matches:
            problems.append(f"共通ファイルの検査対象がありません: {pattern}")
        for path in matches:
            for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
                for term in shared["forbidden"]:
                    if term in line:
                        problems.append(
                            f"共通ファイルに環境固有の記述があります: {path.relative_to(root).as_posix()}:{number}: {term}"
                        )
    return problems


def validate_agents(root: Path, skills: list[str], config_file: Path = CODEX_CONFIG) -> list[str]:
    """Check project agent definitions and reject legacy role registrations."""
    problems: list[str] = []
    config_path = repo_path(root, str(config_file))
    if not config_path.is_file():
        return [f"Codex 設定がありません: {config_file}"]
    try:
        with config_path.open("rb") as stream:
            codex_config = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [f"Codex 設定を読めません: {config_file}: {exc}"]

    roles = codex_config.get("agents")
    if not isinstance(roles, dict):
        return [f"Codex 設定に [agents] がありません: {config_file}"]

    for name in skills:
        role_name = name.removeprefix("delegate-") if name.startswith("delegate-") else name
        if role_name in roles:
            problems.append(f"Codex 設定に旧役割登録が残っています: {role_name}")
        agent_path = repo_path(root, f".codex/agents/{role_name}.toml")
        if not agent_path.is_file():
            problems.append(f"エージェント定義がありません: {agent_path.relative_to(root.resolve())}")
            continue
        try:
            with agent_path.open("rb") as stream:
                agent = tomllib.load(stream)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            problems.append(f"エージェント定義を読めません: {agent_path.relative_to(root.resolve())}: {exc}")
            continue
        if agent.get("name") != role_name:
            problems.append(f"エージェント名が役割名と一致しません: {role_name}")
        for field in ("name", "description", "developer_instructions"):
            if not isinstance(agent.get(field), str) or not agent[field].strip():
                problems.append(f"エージェント {name} の {field} がありません")
    return problems


def _validate_antigravity_memory_context(root: Path) -> list[str]:
    """Check Antigravity memory_context hook registrations and executable reference."""
    label = "antigravity memory_context"
    script = ".agents/hooks/memory_context.py"
    problems: list[str] = []
    if not (root / script).is_file():
        problems.append(f"{label}: missing {script}")
    settings_path = root / ".agents/hooks.json"
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
        section = settings.get("memory-context") if isinstance(settings, dict) else None
        if not isinstance(section, dict):
            raise ValueError
    except (OSError, ValueError):
        return problems + [f"{label}: invalid hook settings"]
    for event in ANTIGRAVITY_MEMORY_EVENTS:
        entries = section.get(event)
        matches = [
            item for item in entries
            if isinstance(item, dict) and "memory_context.py" in str(item.get("command", ""))
        ] if isinstance(entries, list) else []
        if not matches:
            problems.append(f"{label}: missing {event} registration")
            continue
        for item in matches:
            if item.get("type") != "command":
                problems.append(f"{label}: {event} must be a command")
            if type(item.get("timeout")) is not int or item["timeout"] != 10:
                problems.append(f"{label}: {event} timeout must be 10")
            if item.get("command") != ANTIGRAVITY_MEMORY_COMMAND:
                problems.append(f"{label}: {event} command must launch {script}")
    return problems


def validate_memory_context(root: Path, environment: str) -> list[str]:
    """Check every memory hook registration and its executable references."""
    if environment == "antigravity":
        return _validate_antigravity_memory_context(root)
    prefix = f".{environment}"
    script = f"{prefix}/hooks/memory_context.py"
    label = f"{environment} memory_context"
    # These are the supported launchers. Matching the whole command avoids
    # treating comments, quoted text, or unreachable commands as execution.
    if environment == "codex":
        expected_command = 'root="$(git rev-parse --show-toplevel)" && "$root/.venv/bin/python" -X utf8 "$root/.codex/hooks/memory_context.py"'
        expected_windows = "$root = (git rev-parse --show-toplevel); if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; if (-not (Test-Path -LiteralPath (Join-Path $root '.venv/Scripts/python.exe') -PathType Leaf)) { [Console]::Error.WriteLine('Missing project Python: .venv/Scripts/python.exe'); exit 1 }; & (Join-Path $root '.venv/Scripts/python.exe') -X utf8 (Join-Path $root '.codex/hooks/memory_context.py'); exit $LASTEXITCODE"
    else:
        expected_command = 'root="${CLAUDE_PROJECT_DIR:-}"; if [ ! -f "$root/.claude/hooks/memory_context.py" ]; then root="$(git rev-parse --show-toplevel)" || exit; fi; "$root/.venv/$(case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) printf Scripts/python.exe;; *) printf bin/python;; esac)" -X utf8 "$root/.claude/hooks/memory_context.py"'
    problems: list[str] = []
    if not (root / script).is_file():
        problems.append(f"{label}: missing {script}")
    settings_path = root / prefix / ("hooks.json" if environment == "codex" else "settings.json")
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
        hooks = settings.get("hooks") if isinstance(settings, dict) else None
        if not isinstance(hooks, dict):
            raise ValueError
    except (OSError, ValueError):
        return problems + [f"{label}: invalid hook settings"]
    for event in ("SessionStart", "SubagentStart", "UserPromptSubmit"):
        matches = []
        for group in _claude_hook_groups(hooks, event):
            inner = group.get("hooks")
            for item in inner if isinstance(inner, list) else []:
                if isinstance(item, dict) and any("memory_context.py" in str(item.get(key, "")) for key in ("command", "commandWindows")):
                    matches.append((group, item))
        if not matches:
            problems.append(f"{label}: missing {event} registration")
            continue
        sources: set[str] = set()
        for group, item in matches:
            matcher = group.get("matcher", "")
            if event == "SessionStart" and isinstance(matcher, str):
                sources.update(matcher.split("|"))
            if event == "SubagentStart" and matcher not in ("", "*", ".*"):
                problems.append(f"{label}: {event} matcher must include all agents")
            if item.get("type") != "command":
                problems.append(f"{label}: {event} must be a command")
            if environment == "claude" and item.get("shell") != "bash":
                problems.append(f"{label}: {event} must use bash")
            if environment == "codex" and (type(item.get("additionalContextLimit")) is not int or item["additionalContextLimit"] != 0):
                problems.append(f"{label}: {event} additionalContextLimit must be 0")
            command = item.get("command")
            if command != expected_command:
                problems.append(f"{label}: {event} command must launch {script}")
            if environment == "codex":
                command = item.get("commandWindows")
                if command != expected_windows:
                    problems.append(f"{label}: {event} commandWindows must launch {script}")
        required = {"startup", "resume", "clear", "compact", "fork"}
        if event == "SessionStart" and not required <= sources:
            problems.append(f"{label}: {event} matcher missing {', '.join(sorted(required - sources))}")
    return problems


def validate_venv_notice(root: Path, environment: str) -> list[str]:
    """Check that each environment's hook settings reference the .venv notice script for the required events."""
    label = f"{environment} venv_notice"
    prefix = f".{environment}"
    if environment == "antigravity":
        path = root / ".agents/hooks.json"
    else:
        path = root / prefix / ("hooks.json" if environment == "codex" else "settings.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        return [f"{label}: invalid hook settings"]
    keys = ("command", "commandWindows") if environment == "codex" else ("command",)
    problems: list[str] = []
    if environment == "antigravity":
        group = data.get("venv-notice")
        items = group.get("SessionStart") if isinstance(group, dict) else None
        if not any(isinstance(item, dict) and "venv_notice" in str(item.get("command", ""))
                   for item in (items if isinstance(items, list) else [])):
            problems.append(f"{label}: missing venv-notice SessionStart registration")
        return problems
    hooks = data.get("hooks")
    for event in ("SessionStart", "PreToolUse"):
        found: list[dict[str, Any]] = []
        for group in _claude_hook_groups(hooks, event) if isinstance(hooks, dict) else []:
            inner = group.get("hooks")
            for item in inner if isinstance(inner, list) else []:
                if isinstance(item, dict) and any("venv_notice" in str(item.get(key, "")) for key in keys):
                    found.append(item)
        if not found:
            problems.append(f"{label}: missing {event} reference")
        elif environment == "codex" and not any("venv_notice.ps1" in str(item.get("commandWindows", "")) for item in found):
            problems.append(f"{label}: {event} commandWindows must call venv_notice.ps1")
    return problems


def _memory_links(lines: list[str], base: Path) -> set[Path]:
    """Return normalized link targets (fragment removed) found in the lines."""
    found: set[Path] = set()
    for raw in LINK.findall("\n".join(lines)):
        if "://" in raw or raw.startswith(("mailto:", "<")):
            continue
        parts = raw.split()
        target = unquote(parts[0].partition("#")[0]) if parts else ""
        if target:
            found.add(Path(os.path.normpath(base / target)))
    return found


class MemoryBuildError(Exception):
    """The memory index could not be generated."""


@dataclass
class MemoryRecord:
    """One long-term record as the generator and the validator read it."""

    rel: str
    schema: int | None = None
    front: dict[str, Any] = field(default_factory=dict)
    front_ok: bool = True
    title: str = ""
    skills: list[str] = field(default_factory=list)
    summary: str = ""
    state: str | None = None
    state_lines: list[str] = field(default_factory=list)
    has_target: bool = False
    target: str = ""
    recurrence: int = 0
    v1: bool = False
    warnings: list[str] = field(default_factory=list)


def _memory_scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _memory_front(lines: list[str]) -> tuple[dict[str, Any], bool]:
    """Parse the simple front matter (scalars, inline lists, block lists)."""
    values: dict[str, Any] = {}
    ok = True
    key: str | None = None
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        item = re.match(r"^\s+-\s*(.*?)\s*$", raw)
        if item and key is not None and (values.get(key) == "" or isinstance(values.get(key), list)):
            if values[key] == "":
                values[key] = []
            values[key].append(_memory_scalar(item.group(1)))
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*?)\s*$", raw)
        if not match:
            ok = False
            key = None
            continue
        key, value = match.groups()
        if value.startswith("[") and value.endswith("]"):
            values[key] = [_memory_scalar(part) for part in value[1:-1].split(",") if part.strip()]
        else:
            values[key] = _memory_scalar(value)
    return values, ok


def _memory_state_name(value: str) -> str | None:
    for name in ("反映済み", "失効", "見直し必要", "有効"):
        if value.startswith(name):
            return name
    return None


def _memory_skills_from_line(lines: list[str]) -> list[str]:
    """Skills named by the first 関連 Skill line (links to their canonical SKILL.md only)."""
    for line in lines:
        match = MEMORY_SKILL_LINE.match(line)
        if not match:
            continue
        text = MEMORY_SKILL_CUT.split(match.group(1), maxsplit=1)[0]
        return list(dict.fromkeys(MEMORY_SKILL_LINK.findall(text)))
    return []


def _memory_split(text: str) -> tuple[dict[str, Any] | None, bool, list[str]]:
    """(front matter or None, parsed cleanly, body lines)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, True, lines
    end = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if end is None:
        return None, False, lines
    front, ok = _memory_front(lines[1:end])
    return front, ok, lines[end + 1 :]


def _memory_parse(rel: str, text: str) -> MemoryRecord:
    record = MemoryRecord(rel=rel)
    front, ok, body = _memory_split(text)
    record.front_ok = ok
    if front is not None:
        record.front = front
    version = str(record.front.get("schema_version", ""))
    record.schema = int(version) if version.isdigit() else None
    record.v1 = record.schema != 2
    outside = list(_outside_fences("\n".join(body)))
    heading = next((m.group(1) for m in map(MEMORY_H1.match, outside) if m), "")
    record.state_lines = [line.rstrip() for line in outside if MEMORY_STATE.match(line)]
    if len(record.state_lines) == 1:
        record.state = _memory_state_name(MEMORY_STATE.sub("", record.state_lines[0], count=1).strip())
    record.recurrence = sum(1 for line in outside if MEMORY_RECURRENCE.match(line))
    for line in outside:
        if MEMORY_TARGET.match(line):
            record.has_target = True
            record.target = LINK_LABEL.sub(r"\1", MEMORY_TARGET.sub("", line, count=1)).strip()
            break
    title = record.front.get("title")
    record.title = title.strip() if isinstance(title, str) and title.strip() else heading
    if not record.title:
        record.title = PurePath(rel).stem
        record.warnings.append(f"{rel}: 題名を取り出せないためファイル名を使いました")
    skills = record.front.get("related_skills")
    record.skills = [item for item in skills if isinstance(item, str)] if isinstance(skills, list) else _memory_skills_from_line(outside)
    summary = record.front.get("summary")
    record.summary = summary.strip() if isinstance(summary, str) else ""
    if record.front and not ok:
        record.warnings.append(f"{rel}: front matter を解釈できない行があります")
    if front is None and not ok:
        record.warnings.append(f"{rel}: front matter の終了行がありません")
    return record


def _memory_read(path: Path, memory: Path, data: bytes | None = None) -> MemoryRecord:
    rel = path.relative_to(memory).as_posix()
    try:
        text = (path.read_bytes() if data is None else data).decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        record = MemoryRecord(rel=rel, title=path.stem, v1=True)
        record.warnings.append(f"{rel}: 読み取れません（{type(exc).__name__}）")
        return record
    return _memory_parse(rel, text)


def _memory_inputs(memory: Path) -> list[tuple[str, int, int]]:
    """(relative path, size, mtime_ns) of every long-term record, sorted by path."""
    found: list[tuple[str, int, int]] = []

    def walk(directory: Path) -> None:
        try:
            entries = list(os.scandir(directory))
        except FileNotFoundError:
            return
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                walk(Path(entry.path))
            elif entry.name.endswith(".md") and entry.is_file():
                info = entry.stat()
                found.append((Path(entry.path).relative_to(memory).as_posix(), info.st_size, info.st_mtime_ns))

    walk(memory / "long-term")
    return sorted(found)


def _memory_stat_fingerprint(inputs: list[tuple[str, int, int]]) -> str:
    payload = json.dumps([MEMORY_GENERATOR_VERSION, inputs], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _memory_load(memory: Path, inputs: list[tuple[str, int, int]]) -> tuple[list[MemoryRecord], str]:
    """Read every record once; the content fingerprint hashes the same bytes that were parsed."""
    digest = hashlib.sha256(MEMORY_GENERATOR_VERSION.encode("utf-8"))
    records: list[MemoryRecord] = []
    for rel, _, _ in inputs:
        try:
            data = (memory / rel).read_bytes()
        except OSError:
            data = None
        digest.update(rel.encode("utf-8") + b"\0" + (data or b"") + b"\0")
        records.append(_memory_read(memory / rel, memory, data) if data is not None else _memory_read(memory / rel, memory))
    return records, digest.hexdigest()


def _memory_content_fingerprint(memory: Path, inputs: list[tuple[str, int, int]]) -> str:
    digest = hashlib.sha256(MEMORY_GENERATOR_VERSION.encode("utf-8"))
    for rel, _, _ in inputs:
        try:
            data = (memory / rel).read_bytes()
        except OSError:
            data = b""
        digest.update(rel.encode("utf-8") + b"\0" + data + b"\0")
    return digest.hexdigest()


def _memory_entry(record: MemoryRecord, prefix: str, with_summary: bool = True) -> str:
    rel = prefix + record.rel
    if re.search(r"[\s()%#<>]", rel):
        rel = quote(rel, safe="/:-_.~")
    title = record.title.replace("[", "［").replace("]", "］")
    line = f"- [{title}]({rel})"
    return f"{line} {record.summary}" if with_summary and record.summary else line


def _memory_groups(records: list[MemoryRecord], warnings: list[str]) -> tuple[dict[str, list[MemoryRecord]], list[MemoryRecord]]:
    """Active records (有効・見直し必要) per Skill, plus those without any Skill."""
    groups: dict[str, list[MemoryRecord]] = {}
    free: list[MemoryRecord] = []
    for record in records:
        if record.state not in MEMORY_ACTIVE:
            continue
        names = []
        for name in record.skills:
            if not SKILL_NAME.fullmatch(name):
                warnings.append(f"{record.rel}: Skill 名として使えない値を無視しました: {name}")
            elif name not in names:
                names.append(name)
        for name in names:
            groups.setdefault(name, []).append(record)
        if not names:
            free.append(record)
    return dict(sorted(groups.items())), free


def _memory_sections(groups: dict[str, list[MemoryRecord]], free: list[MemoryRecord], prefix: str, with_empty: bool) -> list[str]:
    lines: list[str] = []
    if groups or with_empty:
        lines += ["## Skill 別", ""]
        if not groups:
            lines += ["該当なし。", ""]
        for name, items in groups.items():
            lines += [f"### {name}", "", *(_memory_entry(r, prefix) for r in items), ""]
    if free or with_empty:
        lines += ["## 関連 Skill なし", ""]
        lines += [_memory_entry(r, prefix) for r in free] if free else ["該当なし。"]
        lines.append("")
    return lines


def generate_memory(records: list[MemoryRecord]) -> tuple[dict[str, str], list[str]]:
    """Pure generator: (relative path under the memory folder -> text, warnings)."""
    warnings = [warning for record in records for warning in record.warnings]
    v1 = sum(record.v1 for record in records)
    if v1:
        warnings.insert(0, f"v1 記録が {v1} 件あります（title・関連 Skill は本文から補います）")
    records = sorted(records, key=lambda record: record.rel)
    groups, free = _memory_groups(records, warnings)
    texts: dict[str, str] = {}
    index = [
        "# リポジトリ経験知の索引",
        "",
        "有効・見直し必要の記録を Skill ごとに並べた生成物です（`harness.py memory build` が作ります。手で編集しません）。"
        "リンクは `.harness/state/memory/` からの相対パスです。反映済み・失効を含む全件は `.harness/state/memory/MEMORY.md` にあります。",
        "",
    ]
    body = _memory_sections(groups, free, "", False)
    index += body if body else ["有効・見直し必要の記録はありません。", ""]
    texts["index.md"] = "\n".join(index).rstrip("\n") + "\n"
    for name, items in groups.items():
        texts[f"index/{name}.md"] = "\n".join([
            f"# {name} の経験知",
            "",
            f"`index.md` の「{name}」節と同じ内容の生成物です（手で編集しません）。リンクは `index/` からの相対パスです。",
            "",
            *(_memory_entry(r, "../") for r in items),
        ]) + "\n"
    summary = [
        "# 共有経験知の要約",
        "",
        "反映済み・失効を含む全件の生成物です（`harness.py memory build` が作ります。手で編集しません）。重複判定に使います。",
        "",
        *_memory_sections(groups, free, "", True),
    ]
    for heading, state in (("反映済み", "反映済み"), ("失効", "失効")):
        summary += [f"## {heading}", ""]
        items = [r for r in records if r.state == state]
        for r in items:
            extra = []
            if state == "反映済み":
                extra += [f"反映先：{r.target}" if r.target else "反映先：未記載", f"再発：{r.recurrence} 回"]
            line = _memory_entry(r, "")
            summary.append(line + (" " + "。".join(extra) if extra else ""))
        if not items:
            summary.append("該当なし。")
        summary.append("")
    unknown = [r for r in records if r.state is None]
    summary += ["## 状態不明", ""]
    summary += [_memory_entry(r, "") for r in unknown] or ["該当なし。"]
    summary.append("")
    for r in unknown:
        warnings.append(f"{r.rel}: 状態を取り出せません（「状態不明」節に載せました）")
    texts["MEMORY.md"] = "\n".join(summary).rstrip("\n") + "\n"
    overflow = memory_overflow_text(texts["index.md"], MEMORY_WARN_BUDGET)
    if _memory_escaped_length(overflow) > MEMORY_WARN_BUDGET:
        warnings.append("Skill 目次と関連 Skill なしの一覧が長く、索引が上限を超えたときの注入に収まりません")
    return texts, warnings


def _memory_escaped_length(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False)) - 2


def memory_digest(index_text: str) -> tuple[list[tuple[str, int]], list[str]]:
    """Per-Skill entry counts and the entries without a Skill, read back from index.md."""
    counts: list[tuple[str, int]] = []
    free: list[str] = []
    section = ""
    for line in _outside_fences(index_text):
        if line.startswith("### "):
            section = "skill"
            counts.append((line[4:].strip(), 0))
        elif line.startswith("## "):
            section = "free" if line[3:].strip() == "関連 Skill なし" else ""
        elif line.startswith("- "):
            if section == "skill" and counts:
                counts[-1] = (counts[-1][0], counts[-1][1] + 1)
            elif section == "free":
                free.append(line)
    return counts, free


def memory_overflow_text(index_text: str, budget: int) -> str:
    """What to inject when the whole index does not fit: a Skill table of contents and the Skill-less entries."""
    counts, free = memory_digest(index_text)
    lines = ["索引が長いため全文は載せません。作業で使う Skill のファイルを読んでください。"]
    lines += [f"- {name}（{count}件）: {MEMORY_DIR}/index/{name}.md" for name, count in counts]
    if free:
        lines.append(f"関連 Skill なしの記録（{len(free)}件。リンクは {MEMORY_DIR}/ からの相対パス）:")
        size = _memory_escaped_length("\n".join(lines))
        shown = 0
        for line in free:
            size += _memory_escaped_length(line) + 2
            if size > budget - 200 and shown < len(free):
                break
            lines.append(line)
            shown += 1
        if shown < len(free):
            lines.append(f"他 {len(free) - shown} 件は {MEMORY_DIR}/index.md の「関連 Skill なし」節を読んでください。")
    return "\n".join(lines)


def memory_fallback(root: Path, budget: int) -> str:
    """Titles and links of the active records read straight from long-term/ (no generated files needed)."""
    memory = root / MEMORY_DIR
    inputs = _memory_inputs(memory)
    records = [r for r in _memory_load(memory, inputs)[0] if r.state in MEMORY_ACTIVE]
    lines: list[str] = []
    size = 0
    for record in records:
        line = _memory_entry(record, "", with_summary=False)
        size += _memory_escaped_length(line) + 2
        if size > budget - 200:
            lines.append(f"他 {len(records) - len(lines)} 件は {MEMORY_DIR}/long-term/ を直接たどってください。")
            break
        lines.append(line)
    if not lines:
        return ""
    return f"有効・見直し必要の記録（{MEMORY_DIR}/ からの相対パス）:\n" + "\n".join(lines)


def _memory_write(path: Path, text: str) -> None:
    """Write through a temporary file and os.replace; skip when the bytes are already there."""
    data = text.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


@contextlib.contextmanager
def _memory_lock(path: Path, wait: float):
    """Exclusive lock that never blocks past `wait` seconds; yields whether it was taken."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        deadline = time.monotonic() + wait
        taken = False
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                taken = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        try:
            yield taken
        finally:
            if taken:
                if os.name == "nt":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_UN)


def _memory_missing_links(texts: dict[str, str], memory: Path) -> list[str]:
    missing: list[str] = []
    for rel, text in texts.items():
        base = (memory / rel).parent
        for target in sorted(_memory_links(list(_outside_fences(text)), base)):
            if not target.exists():
                missing.append(f"{rel} → {target.relative_to(memory).as_posix() if target.is_relative_to(memory) else target}")
    return missing


def _memory_state_read(memory: Path) -> dict[str, Any] | None:
    try:
        state = json.loads((memory / MEMORY_BUILD_STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) and state.get("generator") == MEMORY_GENERATOR_VERSION else None


def _memory_freshness(memory: Path) -> str | None:
    """'stat' when the saved stat fingerprint matches, 'content' when only the contents match, else None."""
    state = _memory_state_read(memory)
    if state is None:
        return None
    files = state.get("files")
    if not isinstance(files, list) or not all(isinstance(name, str) and (memory / name).is_file() for name in ["index.md", "MEMORY.md", *files]):
        return None
    inputs = _memory_inputs(memory)
    if state.get("stat") == _memory_stat_fingerprint(inputs):
        return "stat"
    if state.get("content") == _memory_content_fingerprint(memory, inputs):
        return "content"
    return None


def _memory_build_locked(memory: Path) -> list[str]:
    inputs = _memory_inputs(memory)
    stat = _memory_stat_fingerprint(inputs)
    records, content = _memory_load(memory, inputs)
    texts, warnings = generate_memory(records)
    missing = _memory_missing_links(texts, memory)
    if missing:
        raise MemoryBuildError("生成物のリンク先がありません: " + ", ".join(missing[:5]))
    expected = sorted(name for name in texts if name.startswith("index/"))
    for rel in expected:
        _memory_write(memory / rel, texts[rel])
    _memory_write(memory / "index.md", texts["index.md"])
    directory = memory / "index"
    if directory.is_dir():
        for path in directory.glob("*.md"):
            if f"index/{path.name}" not in texts:
                path.unlink()
    _memory_write(memory / "MEMORY.md", texts["MEMORY.md"])
    state = {"generator": MEMORY_GENERATOR_VERSION, "stat": stat, "content": content, "files": expected}
    _memory_write(memory / MEMORY_BUILD_STATE, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    return warnings


def memory_build(root: Path, *, force: bool = False, wait: float = 0.0) -> tuple[str, list[str]]:
    """Generate the index files when the input fingerprint changed.

    Returns (status, warnings); status is skipped (no memory folder), fresh, built or busy
    (another process holds the lock, so the existing files are left as they are)."""
    memory = root / MEMORY_DIR
    if not memory.is_dir():
        return "skipped", []
    if not force and _memory_freshness(memory) == "stat":
        return "fresh", []
    with _memory_lock(root / MEMORY_LOCK, wait) as taken:
        if not taken:
            return "busy", []
        freshness = None if force else _memory_freshness(memory)
        if freshness == "stat":
            return "fresh", []
        if freshness == "content":
            state = _memory_state_read(memory) or {}
            state["stat"] = _memory_stat_fingerprint(_memory_inputs(memory))
            _memory_write(memory / MEMORY_BUILD_STATE, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
            return "fresh", []
        return "built", _memory_build_locked(memory)


def memory_ensure(root: Path) -> str:
    """Hook entry: build when needed and never wait for another builder."""
    return memory_build(root)[0]


def validate_structure(root: Path, config: dict[str, Any], environments: list[str] | None = None) -> list[str]:
    """Validate shared structure plus the selected environments (all configured ones by default)."""
    root = root.resolve()  # TEMP の 8.3 短縮名など、解決済みの子パスと比べられるようにそろえる
    problems: list[str] = []
    structure = config["structure"]
    selected = _environments(structure, environments)
    for relative in config["structure"]["required_files"]:
        path = repo_path(root, relative)
        if not path.is_file():
            problems.append(f"必要なファイルがありません: {relative}")

    for relative in config["structure"]["markdown_dirs"]:
        if not repo_path(root, relative).is_dir():
            problems.append(f"Markdown 走査先ディレクトリがありません: {relative}")

    for name in _checked_skills(config["structure"]):
        path = root / ".agents/skills" / name / "SKILL.md"
        if not path.is_file():
            problems.append(f"Skill がありません: {path.relative_to(root)}")
            continue
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        if not lines or lines[0] != "---":
            problems.append(f"frontmatter がありません: {path.relative_to(root)}")
            continue
        try:
            end = lines.index("---", 1)
        except ValueError:
            problems.append(f"frontmatter の終了行がありません: {path.relative_to(root)}")
            continue
        metadata = dict(
            line.split(":", 1) for line in lines[1:end] if ":" in line
        )
        if metadata.get("name", "").strip() != name:
            problems.append(f"Skill 名がディレクトリ名と一致しません: {path.relative_to(root)}")
        if not metadata.get("description", "").strip():
            problems.append(f"description がありません: {path.relative_to(root)}")

    if structure["skills"]:
        if "environments" not in structure or "codex" in selected:
            problems.extend(validate_agents(root, structure["skills"]))
        if "claude" in selected:
            problems.extend(validate_claude(root, structure))
        if "antigravity" in selected:
            problems.extend(validate_antigravity(root, structure))
        problems.extend(validate_environment_files(root, structure, selected))
    problems.extend(validate_shared_content(root, structure))
    for environment in selected:
        if environment in ("codex", "claude", "antigravity"):
            problems.extend(validate_memory_context(root, environment))
            problems.extend(validate_venv_notice(root, environment))

    anchors: dict[Path, set[str]] = {}
    for path in _markdown_files(root, config):
        if not path.is_file():
            continue
        content = path.read_text(encoding="utf-8-sig")
        for raw in LINK.findall("\n".join(_outside_fences(content))):
            if "://" in raw or raw.startswith(("mailto:", "<")):
                continue
            target, _, fragment = raw.partition("#")
            display = path.relative_to(root).as_posix()
            if target:
                try:
                    resolved = repo_path(root, str(path.parent.relative_to(root) / target))
                except HarnessError:
                    problems.append(f"参照先がリポジトリ外です: {display} → {target}")
                    continue
                if not resolved.exists():
                    problems.append(f"参照先がありません: {display} → {target}")
                    continue
            else:
                resolved = path
            # 形式が不確実なリンク（title 付き・<...>・.md 以外）はアンカーを検査しない。
            if not fragment or raw[0] == "<" or any(c.isspace() for c in raw) or resolved.suffix.lower() != ".md" or not resolved.is_file():
                continue
            if resolved not in anchors:
                anchors[resolved] = _heading_slugs(resolved)
            if unquote(fragment).lower() not in anchors[resolved]:
                problems.append(f"参照先の見出しがありません: {display} → {target or path.name}#{fragment}")
    return problems


def _tail(path: Path, max_chars: int) -> str:
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - max_chars * 4))
        preview = stream.read().decode("utf-8", errors="replace")[-max_chars:]
    return ("…先頭を省略…\n" if size > max_chars * 4 else "") + preview


def _print_safe(message: str, *, file: TextIO | None = None) -> None:
    stream = file if file is not None else sys.stdout
    encoding = stream.encoding or "utf-8"
    print(message.encode(encoding, errors="backslashreplace").decode(encoding), file=stream)


def run_command(root: Path, command: dict[str, Any], checks: dict[str, Any], run_dir: Path) -> bool:
    name = command["name"]
    argv = [sys.executable if part == "{python}" else part for part in command["argv"]]
    stdout_path = run_dir / f"{name}.stdout.log"
    stderr_path = run_dir / f"{name}.stderr.log"
    started = time.monotonic()
    status = "FAIL"
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        try:
            result = subprocess.run(
                argv,
                cwd=root,
                stdout=stdout,
                stderr=stderr,
                timeout=checks["timeout_seconds"],
                check=False,
            )
            if result.returncode == 0:
                status = "PASS"
            else:
                stderr.write(f"終了コード: {result.returncode}\n".encode("utf-8"))
        except subprocess.TimeoutExpired:
            stderr.write(f"時間切れ: {checks['timeout_seconds']} 秒\n".encode("utf-8"))
        except OSError as exc:
            stderr.write(f"起動できません: {exc}\n".encode("utf-8"))

    elapsed = time.monotonic() - started
    _print_safe(f"{name}: {status} ({elapsed:.1f} 秒)")
    if status != "PASS":
        source = stderr_path if stderr_path.stat().st_size else stdout_path
        _print_safe(_tail(source, checks["max_output_chars"]).rstrip())
        _print_safe(f"詳細: {stdout_path.relative_to(root)}, {stderr_path.relative_to(root)}")
    return status == "PASS"


def _memory_build_command(wait: float, force: bool) -> int:
    try:
        status, warnings = memory_build(ROOT, force=force, wait=wait)
    except (OSError, MemoryBuildError) as exc:
        _print_safe(f"生成エラー: {exc}", file=sys.stderr)
        return 1
    for item in warnings:
        _print_safe(f"警告: {item}", file=sys.stderr)
    labels = {"built": "生成しました", "fresh": "最新のため作り直しませんでした", "skipped": f"{MEMORY_DIR} がないため何もしません", "busy": "別のプロセスが生成中のため何もしませんでした"}
    _print_safe(f"memory build: {labels[status]}")
    return 1 if status == "busy" else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="リポジトリ内ハーネスを検査します")
    parser.add_argument("action", choices=("validate", "check", "memory"))
    parser.add_argument("subaction", nargs="?", choices=("build",), help="memory build: 長期記録から index.md・index/・MEMORY.md を生成する")
    parser.add_argument(
        "--env",
        default="all",
        help="検査する実行環境。all は設定済みの全環境（CI 用）、環境名を指定すると共通部分とその環境だけを検査する（ローカル用）",
    )
    parser.add_argument("--force", action="store_true", help="memory build: 指紋が一致していても作り直す")
    args = parser.parse_args()
    if (args.action == "memory") != (args.subaction == "build"):
        parser.error("使い方: harness.py memory build")
    if args.action == "memory":
        return _memory_build_command(30.0, args.force)
    try:
        config = load_config(ROOT)
        load_cleanup_config(ROOT)
        problems = validate_structure(ROOT, config, None if args.env == "all" else [args.env])
    except HarnessError as exc:
        _print_safe(f"設定エラー: {exc}", file=sys.stderr)
        return 2
    if problems:
        for problem in problems:
            _print_safe(f"構造エラー: {problem}", file=sys.stderr)
        return 1
    _print_safe("構造検査: PASS")
    if args.action == "validate":
        return 0

    checks = config["checks"]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-{time.time_ns() % 1000000:06d}"
    run_dir = repo_path(ROOT, checks["log_dir"]) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    passed = [run_command(ROOT, command, checks, run_dir) for command in checks["commands"]]
    _print_safe(f"検査結果: {sum(passed)}/{len(passed)} PASS")
    return 0 if all(passed) else 1


if __name__ == "__main__":
    raise SystemExit(main())
