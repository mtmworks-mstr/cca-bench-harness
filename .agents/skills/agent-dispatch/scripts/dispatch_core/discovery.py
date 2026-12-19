from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    from .common import EXE_NAMES
except ImportError:
    _scripts_dir = str(Path(__file__).resolve().parents[1])
    _added_path = _scripts_dir not in sys.path
    if _added_path:
        sys.path.insert(0, _scripts_dir)
    try:
        from dispatch_core.common import EXE_NAMES
    finally:
        if _added_path and _scripts_dir in sys.path:
            sys.path.remove(_scripts_dir)


SUPPORTED_TARGETS = ('codex', 'claude', 'antigravity')
_EXTENSIONS = {'codex': 'openai.chatgpt', 'claude': 'anthropic.claude-code'}
_NPM_PACKAGES = {'codex': '@openai/codex', 'claude': '@anthropic-ai/claude-code'}
_IDE_DIRS = (".vscode", ".vscode-insiders", ".vscode-server", ".vscode-server-insiders", ".cursor", ".cursor-server", ".windsurf", ".antigravity")
_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def _link(path: Path) -> bool:
    stat = path.lstat()
    return path.is_symlink() or bool(getattr(stat, 'st_file_attributes', 0) & 0x400)


def _semver(value: str):
    match = _VERSION.fullmatch(value)
    if not match:
        return None
    pre = match.group(4)
    try:
        parts = () if pre is None else tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre.split('.'))
        return tuple(map(int, match.group(1, 2, 3))) + (pre is None, parts)
    except ValueError:
        return None


def _running_paths(errors: list[str]) -> set[str] | None:
    paths: set[str] = set()
    try:
        if sys.platform.startswith("linux"):
            for entry in Path('/proc').iterdir():
                if entry.name.isdigit():
                    try:
                        paths.add(os.path.normcase(str((entry / 'exe').resolve(strict=True))))
                    except OSError:
                        pass
        elif sys.platform == 'darwin':
            result = subprocess.run(['/bin/ps', '-axo', 'comm='], capture_output=True, text=True, timeout=10, check=True)
            paths = {os.path.normcase(str(Path(p.strip()).resolve())) for p in result.stdout.splitlines() if p.strip().startswith('/')}
        elif os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            psapi = ctypes.WinDLL('psapi', use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            ids = (wintypes.DWORD * 65536)()
            needed = wintypes.DWORD()
            if not psapi.EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(needed)):
                raise OSError('EnumProcesses failed')
            for pid in ids[:needed.value // ctypes.sizeof(wintypes.DWORD)]:
                handle = kernel.OpenProcess(0x1000, False, pid)
                if handle:
                    try:
                        size = wintypes.DWORD(32768)
                        buf = ctypes.create_unicode_buffer(size.value)
                        if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                            paths.add(os.path.normcase(str(Path(buf.value).resolve())))
                    finally:
                        kernel.CloseHandle(handle)
        else:
            raise OSError('unsupported process enumeration')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        errors.append(f'processes: {error}')
        return None
    return paths


def _walk_executables(directory: Path, name: str, errors: list[str]):
    """Bounded extension scan; never traverse links or junctions."""
    names = {name, name + '.exe'} if os.name == 'nt' else {name}
    known = []
    for relative in ('bin', 'resources/native-binary'):
        base = directory
        try:
            for part in relative.split('/'):
                base = base / part
                if _link(base):
                    raise FileNotFoundError
            if not base.is_dir():
                continue
            for executable in names:
                direct = base / executable
                try:
                    if not _link(direct) and direct.is_file():
                        known.append(direct)
                except FileNotFoundError:
                    pass
            if relative == 'bin':
                with os.scandir(base) as entries:
                    for index, entry in enumerate(entries):
                        if index >= 5000:
                            errors.append(f'extension scan limit: {base}')
                            break
                        platform = Path(entry.path)
                        if _link(platform) or not entry.is_dir(follow_symlinks=False):
                            continue
                        for executable in names:
                            direct = platform / executable
                            try:
                                if not _link(direct) and direct.is_file():
                                    known.append(direct)
                            except FileNotFoundError:
                                pass
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RuntimeError) as error:
            errors.append(f'extension scan {base}: {error}')
    if known:
        yield from sorted(set(known))
        return
    todo = [(directory, 0), (directory / 'resources', 1), (directory / 'bin', 1)]
    count = 0
    while todo:
        folder, depth = todo.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in sorted(entries, key=lambda item: (item.name != 'node_modules', item.name)):
                    count += 1
                    if count > 5000:
                        errors.append(f'extension scan limit: {directory}')
                        return
                    if _link(Path(entry.path)):
                        continue
                    if entry.is_dir(follow_symlinks=False) and depth < 8:
                        if folder == directory and entry.name in ('bin', 'resources'):
                            continue
                        todo.append((Path(entry.path), depth + 1))
                    elif entry.name.lower() in names and entry.is_file(follow_symlinks=False):
                        yield Path(entry.path)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RuntimeError) as error:
            errors.append(f'extension scan {folder}: {error}')


def discover(target: str, root: Path) -> tuple[list[dict], list[str]]:
    if target not in SUPPORTED_TARGETS:
        raise ValueError('unknown target')
    exe_name = EXE_NAMES[target]
    errors: list[str] = []
    raw: list[tuple[Path, str, tuple[str, str] | None]] = []
    groups: dict[tuple[str, str], list[dict]] = {}
    home = Path.home()

    def add(path, source, group=None):
        try:
            path = Path(path)
            if '\0' in str(path):
                raise ValueError('NUL in path')
            if path.is_absolute():
                raw.append((path, source, group))
            else:
                errors.append(f'{source}: absolute path required')
        except (ValueError, TypeError, OSError) as error:
            errors.append(f'{source}: {error}')

    config = root / '.harness/state' / 'skills' / 'agent-dispatch' / 'agents.json'
    try:
        data = json.loads(config.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError('expected an object')
        if target in data:
            add(data[target]['executable'], 'agents.json')
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError) as error:
        errors.append(f'agents.json: {error}')
    envname = 'AGENT_DISPATCH_' + target.upper()
    if os.environ.get(envname):
        add(os.environ[envname], envname)
    if target == 'antigravity' and os.environ.get('ANTIGRAVITY_AGENTAPI_EXE'):
        add(os.environ['ANTIGRAVITY_AGENTAPI_EXE'], 'ANTIGRAVITY_AGENTAPI_EXE')
    names = [exe_name + '.exe', exe_name + '.cmd', exe_name + '.bat', exe_name] if os.name == 'nt' else [exe_name]
    def path_entry(value: str) -> str:
        value = value.strip()
        return value[1:-1] if len(value) >= 2 and value[0] == value[-1] == '"' else value

    dirs = [(Path(p), 'PATH') for item in os.environ.get('PATH', '').split(os.pathsep) if (p := path_entry(item))]
    dirs += [(home / p, 'standard') for p in ('.local/bin', '.npm-global/bin', '.cargo/bin', '.gemini/bin')]
    if os.name == 'nt':
        for key, suffix in (('APPDATA', 'npm'), ('LOCALAPPDATA', 'Microsoft/WinGet/Links')):
            if os.environ.get(key):
                dirs.append((Path(os.environ[key]) / suffix, 'standard'))
        dirs.append((home / 'scoop/shims', 'standard'))
    else:
        dirs += [(Path(p), 'standard') for p in ('/usr/local/bin', '/usr/bin')]
        if sys.platform == 'darwin':
            dirs.append((Path('/opt/homebrew/bin'), 'standard'))
    for folder, source in dirs:
        for name in names:
            add(folder / name, source)
    package = _NPM_PACKAGES.get(target)
    if package:
        npm_roots = set()
        for folder, _source in dirs:
            for base in (folder / 'node_modules', folder.parent / 'lib/node_modules'):
                package_dir = base / package
                if str(package_dir) in npm_roots or '\0' in str(package_dir):
                    continue
                npm_roots.add(str(package_dir))
                try:
                    if package_dir.is_dir() and not _link(package_dir):
                        for exe in _walk_executables(package_dir, exe_name, errors):
                            add(exe, 'npm:' + str(package_dir))
                except (OSError, ValueError, RuntimeError) as error:
                    errors.append(f'npm {package_dir}: {error}')

    extension_id = _EXTENSIONS.get(target)
    if extension_id:
        roots = [(home / p / 'extensions', p) for p in _IDE_DIRS]
        if os.environ.get('VSCODE_EXTENSIONS'):
            roots.append((Path(os.environ['VSCODE_EXTENSIONS']), 'VSCODE_EXTENSIONS'))
        seen_roots = set()
        for extroot, label in roots:
            if not extroot.is_absolute():
                errors.append(f'{label}: absolute path required')
                continue
            try:
                if _link(extroot):
                    errors.append(f'extensions {extroot}: link is not traversed')
                    continue
            except FileNotFoundError:
                continue
            except (OSError, ValueError, RuntimeError) as error:
                errors.append(f'extensions {extroot}: {error}')
                continue
            try:
                key = os.path.normcase(str(extroot.resolve()))
            except (OSError, ValueError, RuntimeError) as error:
                errors.append(f'extensions {extroot}: {error}')
                continue
            if key in seen_roots:
                continue
            seen_roots.add(key)
            try:
                children = list(extroot.iterdir())
            except FileNotFoundError:
                continue
            except OSError as error:
                errors.append(f'extensions {extroot}: {error}')
                continue
            group = (key, extension_id)
            for child in children:
                try:
                    if _link(child) or not child.is_dir():
                        continue
                    manifest_path = child / 'package.json'
                    if _link(manifest_path):
                        errors.append(f'manifest {child}: link is not traversed')
                        continue
                    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                    identity = f"{manifest['publisher']}.{manifest['name']}".lower()
                    version = manifest['version']
                    if identity != group[1]:
                        continue
                    if not isinstance(version, str):
                        version = '<invalid:' + json.dumps(version, sort_keys=True) + '>'
                    if _semver(version) is None:
                        errors.append(f'manifest {child}: invalid version')
                    info = {'ide': label, 'root': str(extroot.resolve()), 'id': identity, 'version': version, 'extension_path': str(child.resolve())}
                    groups.setdefault(group, []).append(info)
                    for exe in _walk_executables(child, exe_name, errors):
                        add(exe, 'extension:' + label, group)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
                    errors.append(f'manifest {child}: {error}')
    running = _running_paths(errors)
    for path in sorted(running or ()):
        if Path(path).name.lower() in names:
            add(path, 'process')
    candidates: dict[str, dict] = {}
    associated: dict[str, set] = {}
    for path, source, group in raw:
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_file():
                continue
            canonical = str(resolved)
            key = os.path.normcase(canonical)
            if key not in candidates:
                digest = hashlib.sha256()
                with resolved.open('rb') as stream:
                    is_script = stream.read(2) == b'#!'
                    stream.seek(0)
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(chunk)
                candidates[key] = {'path': canonical, 'sha256': digest.hexdigest(), 'sources': [], 'extensions': [], 'running': True if running is not None and key in running else None, 'recommended': False, '_script': is_script}
                associated[key] = set()
            if source not in candidates[key]['sources']:
                candidates[key]['sources'].append(source)
            if group:
                associated[key].add(group)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RuntimeError) as error:
            errors.append(f'candidate {path}: {error}')
    running_groups = {group for key, candidate in candidates.items() if candidate['running'] for group in associated[key]}
    for key, candidate in candidates.items():
        sets = []
        for group in sorted(associated[key]):
            versions = sorted(groups[group], key=lambda x: (x['extension_path'], x['version']))
            sets.extend(versions)
        candidate['extensions'] = sets
        identity_sets = [{k: v[k] for k in ('root', 'id', 'version', 'extension_path')} for v in sets]
        identity = [target, key, candidate['sha256'], identity_sets]
        candidate['id'] = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()
        own = [v for v in sets if Path(candidate['path']).is_relative_to(Path(v['extension_path']))]
        candidate['extension_version'] = own[0]['version'] if len(own) == 1 else None
        candidate['version_status'] = 'unknown'
        candidate['prerelease'] = None
        native = not candidate.pop('_script') and Path(candidate['path']).suffix.lower() not in ('.cmd', '.bat', '.js', '.ps1', '.sh')
        if own:
            version = _semver(own[0]['version'])
            comparable = [_semver(v['version']) for v in sets if v['root'] == own[0]['root'] and v['id'] == own[0]['id']]
            group = (os.path.normcase(own[0]['root']), own[0]['id'])
            if group in running_groups:
                candidate['recommended'] = native and bool(candidate['running'])
            if version is not None:
                candidate['prerelease'] = not version[3]
                if all(v is not None for v in comparable):
                    candidate['version_status'] = 'latest' if version == max(comparable) else 'older'
                    stable = [v for v in comparable if v[3]]
                    preferred = max(stable or comparable)
                    if group not in running_groups:
                        candidate['recommended'] = native and version == preferred
        else:
            candidate['recommended'] = native
        candidate['sources'].sort()
    return sorted(candidates.values(), key=lambda c: os.path.normcase(c['path'])), list(dict.fromkeys(errors))
