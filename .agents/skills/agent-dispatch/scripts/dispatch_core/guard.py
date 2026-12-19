from __future__ import annotations

import contextlib
import hashlib
import os
import re
import stat
import subprocess
from pathlib import Path


class GuardError(Exception):
    """The executable cannot be protected or is incompatible."""


def _components(path: Path):
    return list(reversed((path, *path.parents)))


def _posix_check(path: Path):
    trusted = {0, os.geteuid()}
    for part in _components(path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid not in trusted or info.st_mode & 0o022:
            raise GuardError('untrusted owner, writable path, or link')
        if part != path and not stat.S_ISDIR(info.st_mode):
            raise GuardError('path component is not a directory')
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_mode & 0o111:
        raise GuardError('executable is not a single-link regular executable')


@contextlib.contextmanager
def _windows_hold(path: Path):
    import ctypes
    from ctypes import wintypes

    class FileInfo(ctypes.Structure):
        _fields_ = [('attributes', wintypes.DWORD), ('creation', wintypes.FILETIME),
                    ('access', wintypes.FILETIME), ('write', wintypes.FILETIME),
                    ('volume', wintypes.DWORD), ('size_hi', wintypes.DWORD),
                    ('size_lo', wintypes.DWORD), ('links', wintypes.DWORD),
                    ('index_hi', wintypes.DWORD), ('index_lo', wintypes.DWORD)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInfo)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handles = []
    try:
        for part in _components(path):
            directory = part != path
            handle = kernel.CreateFileW(str(part), 0x80 if directory else 0x80000000,
                                        3 if directory else 1, None, 3,
                                        0x00200000 | (0x02000000 if directory else 0), None)
            if handle == ctypes.c_void_p(-1).value:
                raise GuardError(f'cannot protect executable path (Windows error {ctypes.get_last_error()})')
            handles.append(handle)
            info = FileInfo()
            if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
                raise GuardError('cannot inspect protected handle')
            if info.attributes & 0x400 or bool(info.attributes & 0x10) != directory:
                raise GuardError('reparse point or invalid file type')
            if not directory and info.links != 1:
                raise GuardError('hard-linked executable')
        yield
    finally:
        for handle in reversed(handles):
            kernel.CloseHandle(handle)


@contextlib.contextmanager
def protected(path: str, sha256: str):
    """Hold Windows handles or verify a trusted POSIX path, then check its digest.

    Concurrent changes by a trusted POSIX owner are outside this guarantee.
    """
    try:
        candidate = Path(path)
        if not candidate.is_absolute() or os.path.normcase(str(candidate.resolve(strict=True))) != os.path.normcase(str(candidate)):
            raise GuardError('canonical absolute executable path required')
        if not re.fullmatch(r'[0-9a-f]{64}', sha256):
            raise GuardError('invalid sha256')
        if os.name == 'nt':
            if candidate.suffix.lower() != '.exe':
                raise GuardError('Windows wrappers are not protected')
            protection = _windows_hold(candidate)
        elif os.name == 'posix':
            _posix_check(candidate)
            protection = contextlib.nullcontext()
        else:
            raise GuardError('unsupported platform')
        with protection:
            digest = hashlib.sha256()
            with candidate.open('rb') as stream:
                first = stream.read(1024 * 1024)
                if first.startswith(b'#!'):
                    raise GuardError('script wrappers are not protected')
                digest.update(first)
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            if digest.hexdigest() != sha256:
                raise GuardError('executable digest changed')
            yield
    except GuardError:
        raise
    except (OSError, ValueError) as error:
        raise GuardError(f'cannot protect executable: {error}') from error


def _output(argv: list[str], *, include_stderr: bool = False) -> str:
    try:
        result = subprocess.run(argv, shell=False, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=10, check=True)
        stdout = result.stdout.decode('utf-8', errors='replace')
        if not include_stderr:
            return stdout
        stderr = result.stderr.decode('utf-8', errors='replace')
        return '\n'.join(part for part in (stdout, stderr) if part)
    except (OSError, subprocess.SubprocessError) as error:
        raise GuardError(f'CLI probe failed: {error}') from error


def probe(target: str, path: str, sha256: str) -> str:
    if target not in ('codex', 'claude', 'antigravity'):
        raise GuardError('unknown CLI target')
    with protected(path, sha256):
        if target == 'antigravity':
            version = _output([path, '--version'], include_stderr=True).strip()
            if not re.search(r'\d+\.\d+', version):
                raise GuardError('CLI product or version not recognized')
            help_text = _output([path, '--help'], include_stderr=True)
            required_flags = (
                '--print',
                '--output-format',
                '--conversation',
                '--resume',
                '--mode',
                '--sandbox',
                '--settings',
            )
            if not re.search(r'\busage of agy\b', help_text, re.I) or any(flag not in help_text for flag in required_flags):
                raise GuardError('required Antigravity CLI features unavailable')
            return version
        version = _output([path, '--version']).strip()
        if not re.search(r'\b' + target + r'\b', version, re.I) or not re.search(r'\d+\.\d+', version):
            raise GuardError('CLI product or version not recognized')
        if target == 'codex':
            help_text = _output([path, 'exec', '--help'])
            resume_text = _output([path, 'exec', 'resume', '--help'])
            if any(flag not in help_text + resume_text for flag in ('--json', '--output-last-message', '--sandbox')) or 'resume' not in help_text.lower():
                raise GuardError('required Codex CLI features unavailable')
        else:
            help_text = _output([path, '--help'])
            if any(flag not in help_text for flag in ('--print', '--output-format', '--resume', '--permission-mode', '--allowedTools')):
                raise GuardError('required Claude CLI features unavailable')
        return version
