"""daily_suite.py のテスト分類網羅性・配布先互換・git 非起動を検証する単体テスト。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence, Set as AbstractSet
import contextlib
import importlib.util
import io
import json
from pathlib import Path, PurePosixPath
import sys
import tempfile
import unittest
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]

if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import daily_suite


def managed_test_modules(repo_root: Path) -> tuple[bool, set[str]]:
    """管理対象の .harness/tests/ 直下の test_*.py モジュール名集合を返す。"""
    lock_path = repo_root / ".harness" / "deployed.lock"
    if lock_path.is_file():
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        files = data.get("files") if isinstance(data, dict) else None
        if not isinstance(files, dict):
            raise ValueError(f"Invalid deployed.lock files mapping: {lock_path}")
        modules: set[str] = set()
        for rel_path, entry in files.items():
            if not isinstance(entry, dict) or entry.get("obsolete", False):
                continue
            posix_path = PurePosixPath(rel_path)
            parts = posix_path.parts
            if (
                len(parts) == 3
                and parts[0] == ".harness"
                and parts[1] == "tests"
                and posix_path.name.startswith("test_")
                and posix_path.suffix == ".py"
            ):
                modules.add(posix_path.stem)
        return True, modules

    tests_dir = repo_root / ".harness" / "tests"
    modules = {
        path.stem
        for path in tests_dir.glob("test_*.py")
        if path.is_file()
    }
    return False, modules


def find_classification_issues(
    repo_root: Path,
    tests: Sequence[str],
    excluded_modules: Mapping[str, str],
    source_only_modules: AbstractSet[str],
) -> list[str]:
    """daily_suite の登録・除外分類に漏れ・重複・空理由・存在しない除外名があれば返す。"""
    is_deployed, managed = managed_test_modules(repo_root)
    registered = {name.split(".", 1)[0] for name in tests}
    excluded = set(excluded_modules.keys())

    issues: list[str] = []

    unclassified = sorted(managed - (registered | excluded))
    if unclassified:
        issues.append(f"未分類のテストモジュール: {unclassified}")

    overlap = sorted(registered & excluded)
    if overlap:
        issues.append(f"TESTS と EXCLUDED_MODULES の両方に重複登録: {overlap}")

    blank_reasons = sorted(
        mod
        for mod, reason in excluded_modules.items()
        if not isinstance(reason, str) or not reason.strip()
    )
    if blank_reasons:
        issues.append(f"除外理由が空のモジュール: {blank_reasons}")

    allowed_absent = set(source_only_modules) if is_deployed else set()
    stale_exclusions = sorted((excluded - allowed_absent) - managed)
    if stale_exclusions:
        issues.append(f"実在しない EXCLUDED_MODULES の指定: {stale_exclusions}")

    return issues


class DailySuiteCoverageTests(unittest.TestCase):
    """daily_suite.py の分類整合性とオフライン基準を検証する。"""

    def test_all_managed_test_modules_are_classified(self) -> None:
        issues = find_classification_issues(
            REPO_ROOT,
            daily_suite.TESTS,
            daily_suite.EXCLUDED_MODULES,
            daily_suite.SOURCE_ONLY_MODULES,
        )
        self.assertEqual(issues, [])

    def test_deployed_repo_ignores_user_tests_and_source_only_exclusions(self) -> None:
        base_modules = {
            path.stem
            for path in TESTS_DIR.glob("test_*.py")
            if path.is_file() and path.stem not in daily_suite.SOURCE_ONLY_MODULES
        }
        files_map: dict[str, dict[str, object]] = {
            f".harness/tests/{mod}.py": {
                "sha": "a" * 40,
                "kind": "copy",
                "obsolete": False,
            }
            for mod in sorted(base_modules)
        }
        files_map[".harness/tests/test_legacy_removed.py"] = {
            "sha": "b" * 40,
            "kind": "copy",
            "obsolete": True,
        }
        files_map[".harness/tests/nested/test_sub.py"] = {
            "sha": "c" * 40,
            "kind": "copy",
            "obsolete": False,
        }

        with tempfile.TemporaryDirectory() as tmp_dir:
            fake_repo = Path(tmp_dir)
            fake_tests = fake_repo / ".harness" / "tests"
            fake_tests.mkdir(parents=True)
            (fake_tests / "nested").mkdir()

            for mod in base_modules:
                (fake_tests / f"{mod}.py").write_text("", encoding="utf-8")
            (fake_tests / "test_legacy_removed.py").write_text("", encoding="utf-8")
            (fake_tests / "test_custom_app.py").write_text("", encoding="utf-8")
            (fake_tests / "nested" / "test_sub.py").write_text("", encoding="utf-8")

            lock_path = fake_repo / ".harness" / "deployed.lock"
            lock_data = {
                "schema_version": 1,
                "source_commit": "0" * 40,
                "source_dirty": False,
                "deployed_at": "2026-12-16T00:00:00+00:00",
                "files": files_map,
                "regions": {},
                "choices": {},
            }
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")

            is_deployed, managed = managed_test_modules(fake_repo)
            self.assertTrue(is_deployed)
            self.assertNotIn("test_custom_app", managed)
            self.assertNotIn("test_legacy_removed", managed)
            self.assertNotIn("test_sub", managed)
            self.assertNotIn("test_harness_deploy", managed)

            issues = find_classification_issues(
                fake_repo,
                daily_suite.TESTS,
                daily_suite.EXCLUDED_MODULES,
                daily_suite.SOURCE_ONLY_MODULES,
            )
            self.assertEqual(issues, [])

            (fake_tests / "test_unclassified_new.py").write_text("", encoding="utf-8")
            files_map[".harness/tests/test_unclassified_new.py"] = {
                "sha": "d" * 40,
                "kind": "copy",
                "obsolete": False,
            }
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")

            detected = find_classification_issues(
                fake_repo,
                daily_suite.TESTS,
                daily_suite.EXCLUDED_MODULES,
                daily_suite.SOURCE_ONLY_MODULES,
            )
            self.assertEqual(len(detected), 1, detected)
            self.assertIn("test_unclassified_new", detected[0])

    def test_agent_dispatch_daily_tests_do_not_invoke_git(self) -> None:
        target_names = [
            name
            for name in daily_suite.TESTS
            if name.startswith("test_agent_dispatch.")
        ]
        self.assertTrue(target_names, "test_agent_dispatch の代表テストが daily_suite.TESTS に無い")

        module_name = "_isolated_test_agent_dispatch"
        target_path = TESTS_DIR / "test_agent_dispatch.py"
        spec = importlib.util.spec_from_file_location(module_name, target_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)

        saved_sys_path = list(sys.path)
        sys.modules[module_name] = module
        try:
            with contextlib.ExitStack() as stack:
                run_mock = stack.enter_context(
                    mock.patch(
                        "subprocess.run",
                        side_effect=AssertionError(
                            "subprocess.run must not be called by daily agent-dispatch tests"
                        ),
                    )
                )
                spec.loader.exec_module(module)

                ensure_mock = None
                if hasattr(module, "_ensure_git_template"):
                    ensure_mock = stack.enter_context(
                        mock.patch.object(
                            module,
                            "_ensure_git_template",
                            side_effect=AssertionError(
                                "_ensure_git_template must not be called"
                            ),
                        )
                    )

                set_up_module = getattr(module, "setUpModule", None)
                if callable(set_up_module):
                    set_up_module()

                suite = unittest.TestSuite()
                for full_name in target_names:
                    _, class_name, method_name = full_name.split(".")
                    test_cls = getattr(module, class_name)
                    suite.addTest(test_cls(method_name))

                stream = io.StringIO()
                result = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)

                self.assertEqual(result.testsRun, len(target_names), stream.getvalue())
                self.assertEqual(len(result.skipped), 0, stream.getvalue())
                self.assertTrue(result.wasSuccessful(), stream.getvalue())
                run_mock.assert_not_called()
                if ensure_mock is not None:
                    ensure_mock.assert_not_called()
                self.assertEqual(getattr(module, "_TEMPLATE", {}), {})
        finally:
            tear_down_module = getattr(module, "tearDownModule", None)
            if callable(tear_down_module):
                tear_down_module()
            sys.modules.pop(module_name, None)
            sys.path[:] = saved_sys_path


if __name__ == "__main__":
    unittest.main()
