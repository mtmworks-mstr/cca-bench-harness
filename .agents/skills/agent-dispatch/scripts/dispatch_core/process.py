from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ChildResult:
    returncode: int | None
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False
    interrupted: bool = False


def _kill_tree(proc: subprocess.Popen) -> None:
    with contextlib.suppress(OSError, ProcessLookupError):
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()


def _run_child(argv: list[str], data: bytes, cwd: Path, timeout: float) -> ChildResult:
    """引数配列・UTF-8 bytes の stdin・Git ルートの cwd で子を実行する。"""
    options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(cwd),
        **options,
    )
    try:
        out, err = proc.communicate(data, timeout=timeout)
        return ChildResult(proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            # 孫プロセスがパイプを握り続ける場合は、もう一度止めてから、読むのを諦める。
            _kill_tree(proc)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                with contextlib.suppress(OSError, ValueError):
                    if stream:
                        stream.close()
            out, err = b"", b""
        return ChildResult(None, out, err, timed_out=True)
    except BaseException:
        _kill_tree(proc)
        raise


def create_temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="agent-dispatch-"))


def remove_temp_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
