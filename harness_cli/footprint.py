"""Receipts for a runtime created exclusively by the installer for one tool home.

Reused Conda installations are never inferred to be owned from their name. Each
file is removed only while it still matches the initial runtime receipt.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import sysconfig
import tempfile

from . import distribution as dist
from .paths import user_home
from .shell import _replace_profile

MARKER = '.harness-runtime-owner'
RECEIPT = '.harness-runtime-files.json'
# A cold Linux installation includes Miniforge's own environment and package cache.
MAX_RUNTIME_FILES = 100000
TRANSPORT = 'runtime-transport.json'
PENDING_TRANSPORT = '.runtime-transport.pending.json'
TRANSPORT_DIRS = ('websockets', 'websockets-15.0.1.dist-info')


def _relative(name: str) -> str:
    # Native Conda package paths are platform-specific. The portable source
    # archive validator must not reject valid Unix names such as `con`.
    if os.name == 'nt':
        return dist._relative(name)
    if (not isinstance(name, str) or not name or '\0' in name or PurePosixPath(name).is_absolute()
            or any(part in {'', '.', '..'} for part in name.split('/'))):
        raise ValueError('Unsafe runtime receipt path: ' + repr(name))
    return name


def marker(data_root: Path) -> bytes:
    return ('harness-codex runtime v1\n' + str(data_root.resolve()) + '\n').encode('utf-8')


def validate_root(root: Path, data_root: Path) -> Path:
    from .installation_paths import binding
    if (Path(data_root) / 'active.json').is_file():
        root = binding(data_root).path(str(root))
    root, data_root = dist._storage_path(root).resolve(), dist._storage_path(data_root).resolve()
    if root == data_root or root in data_root.parents or data_root in root.parents:
        raise ValueError('Runtime and CLI storage must be separate directories')
    contents = dist._storage_path(root / MARKER).read_text(encoding='utf-8').splitlines()
    if len(contents) != 2 or contents[0] != 'harness-codex runtime v1':
        raise ValueError('Runtime ownership marker does not match this tool installation')
    bound = _runtime_binding(root, data_root)
    if dist._storage_path(bound.path(contents[1])).resolve() != data_root:
        raise ValueError('Runtime ownership marker does not match this tool installation')
    return root


def _runtime_binding(root, data_root):
    from .installation_paths import Binding, binding
    if (data_root / 'active.json').is_file():
        return binding(data_root)
    receipt = root / RECEIPT
    if receipt.is_file():
        value = dist._read_json(receipt, max_bytes=dist.MAX_FILE_BYTES)
        if not all(isinstance(value.get(key), str) for key in ('dataRoot', 'condaRegistration', 'root')):
            raise ValueError('Invalid runtime binding; preserve the current installation')
        original = value['dataRoot']
        return Binding(data_root, {'launchers': {str(Path(original) / 'launcher.py'): ''},
                                  'binDir': value['condaRegistration'], 'python': value['root']})
    return Binding(data_root, {'launchers': {str(data_root / 'launcher.py'): ''},
                              'binDir': str(root), 'python': str(root)})


def _entry(path: Path) -> dict:
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode):
        return {'link': os.readlink(path)}
    if not stat.S_ISREG(before.st_mode) or getattr(before, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Runtime ownership requires regular files or Unix symlinks')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    after = path.lstat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise ValueError('Runtime file changed during inspection')
    return {'sha256': digest.hexdigest(), 'size': before.st_size}


def _windows_registration(root: Path) -> dict:
    if os.name != 'nt':
        return {}
    import winreg
    base = r'Software\Microsoft\Windows\CurrentVersion\Uninstall'
    result = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as parent:
            for index in range(winreg.QueryInfoKey(parent)[0]):
                name = winreg.EnumKey(parent, index)
                with winreg.OpenKey(parent, name) as child:
                    subkeys, count, _ = winreg.QueryInfoKey(child)
                    values = {entry[0]: [entry[1], entry[2]] for entry in (winreg.EnumValue(child, i) for i in range(count))}
                location = values.get('InstallLocation', [None])[0]
                if (not subkeys and isinstance(location, str) and Path(location).resolve() == root
                        and all(type(v[0]) in {str, int} for v in values.values())):
                    result[base + '\\' + name] = values
    except (FileNotFoundError, PermissionError):
        # An unreadable registration is never a candidate for removal.
        pass
    return result


def record(root: Path, data_root: Path, *, attach: bool = True, fresh: bool = False, prepared: dict | None = None) -> dict:
    """Inventory only a newly created runtime and retain the preflight digest through activation."""
    root, data_root = validate_root(root, data_root), dist._storage_path(data_root).resolve()
    prefix = Path(sys.prefix).resolve()
    if root not in prefix.parents or prefix.name != 'harness':
        raise ValueError('Owned runtime must contain the running harness environment')
    receipt_path = dist._storage_path(root / RECEIPT)
    reference_path = dist._storage_path(data_root / 'runtime.json')
    if reference_path.exists():
        reference = dist._read_json(reference_path)
        if not receipt_path.is_file():
            raise ValueError('Recorded runtime receipt is missing; preserving files instead of claiming them again')
        if prepared is not None and reference != prepared:
            raise ValueError('Runtime reference changed during installation; preserving files')
        if inspect(reference, data_root)['root'] != str(root):
            raise ValueError('Recorded runtime belongs to another installation; preserving files')
        return reference
    if prepared is None:
        if not fresh or receipt_path.exists() or os.path.lexists(data_root / 'active.json'):
            raise ValueError('Runtime has no trusted installation reference; preserve it and retry with a fresh runtime')
        files, directories = {}, ['.']
        for directory, dirs, names in os.walk(root, followlinks=False):
            parent = Path(directory)
            for name in list(dirs):
                path = parent / name
                if path.is_symlink():
                    files[path.relative_to(root).as_posix()] = _entry(path)
                    if len(files) > MAX_RUNTIME_FILES:
                        raise ValueError('Runtime receipt exceeds the supported file count')
                    dirs.remove(name)
                else:
                    dist._storage_path(path)
                    directories.append(path.relative_to(root).as_posix())
            for name in names:
                path = parent / name
                files[path.relative_to(root).as_posix()] = _entry(path)
                if len(files) > MAX_RUNTIME_FILES:
                    raise ValueError('Runtime receipt exceeds the supported file count')
        value = {'schema': 1, 'root': str(root), 'dataRoot': str(data_root),
                 'files': files, 'directories': directories,
                 'condaRegistration': str(user_home() / '.conda/environments.txt'),
                 'registry': _windows_registration(root)}
        payload = json.dumps(value, sort_keys=True).encode('utf-8')
        if len(payload) > dist.MAX_FILE_BYTES:
            raise ValueError('Runtime receipt is too large')
        with receipt_path.open('xb') as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        prepared = {'schema': 1, 'root': str(root), 'receiptSha256': hashlib.sha256(payload).hexdigest()}
    if inspect(prepared, data_root)['root'] != str(root):
        raise ValueError('Prepared runtime belongs to another installation; preserving files')
    if attach:
        dist._write_json(reference_path, prepared, expected=None)
    return prepared


def inspect(reference: dict, data_root: Path) -> dict:
    if (not isinstance(reference, dict) or set(reference) != {'schema', 'root', 'receiptSha256'}
            or type(reference['schema']) is not int or reference['schema'] != 1
            or not isinstance(reference['root'], str) or not Path(reference['root']).is_absolute()
            or not isinstance(reference['receiptSha256'], str) or not re.fullmatch('[0-9a-f]{64}', reference['receiptSha256'])):
        raise ValueError('Invalid owned-runtime reference')
    root = validate_root(reference['root'], data_root)
    data_root = dist._storage_path(data_root).resolve()
    if root == data_root or root in data_root.parents or data_root in root.parents:
        raise ValueError('Runtime and CLI storage overlap')
    receipt = dist._storage_path(root / RECEIPT)
    if receipt.stat().st_size > dist.MAX_FILE_BYTES:
        raise ValueError('Runtime receipt is too large')
    with receipt.open('rb') as stream:
        payload = stream.read(dist.MAX_FILE_BYTES + 1)
    if len(payload) > dist.MAX_FILE_BYTES or hashlib.sha256(payload).hexdigest() != reference['receiptSha256']:
        raise ValueError('Runtime ownership receipt changed; preserving the runtime')
    value = json.loads(payload.decode('utf-8'))
    if not isinstance(value, dict):
        raise ValueError('Invalid runtime receipt')
    bound = _runtime_binding(root, data_root)
    for field in ('root', 'dataRoot', 'condaRegistration'):
        value[field] = bound.path(value.get(field))
    if value.get('schema') != 1 or value.get('root') != str(root) or value.get('dataRoot') != str(data_root):
        raise ValueError('Runtime receipt does not match the selected installation')
    if not isinstance(value.get('files'), dict) or not isinstance(value.get('directories'), list):
        raise ValueError('Invalid runtime file list')
    for name, expected in value['files'].items():
        _relative(name)
        if (not isinstance(expected, dict) or not (set(expected) == {'link'} or set(expected) == {'sha256', 'size'})):
            raise ValueError('Invalid runtime file fingerprint')
        if 'sha256' in expected and (not isinstance(expected['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', expected['sha256'])
                                    or type(expected['size']) is not int or expected['size'] < 0):
            raise ValueError('Invalid runtime file hash/size')
        if 'link' in expected and not isinstance(expected['link'], str):
            raise ValueError('Invalid runtime link')
    if value['files'].get(MARKER) != _entry(root / MARKER) or RECEIPT in value['files']:
        raise ValueError('Runtime marker fingerprint mismatch')
    for name in value['directories']:
        if name != '.':
            _relative(name)
    return {**value, 'receiptSha256': reference['receiptSha256']}


def _transport_site(root: Path) -> Path:
    """Resolve Python's package directory only within the selected dedicated runtime."""
    prefix = root / 'envs/harness'
    if os.name == 'nt':
        return dist._storage_path(prefix / 'Lib/site-packages')
    site = dist._storage_path(sysconfig.get_path('purelib', vars={'base': str(prefix), 'platbase': str(prefix)}))
    if (not site.is_relative_to(prefix)
            or not re.fullmatch(r'lib(?:64)?/python[0-9]+\.[0-9]+t?/site-packages', site.relative_to(prefix).as_posix())):
        raise ValueError('Python package directory is outside the dedicated runtime; files preserved')
    return site


def _transport_files(staged: Path, relative_site: str) -> tuple[dict, list]:
    """Inventory only the two new wheel directories in a private pip target."""
    # pip --target can also generate a console command. Never add it to PATH.
    for directory in ('bin', 'Scripts'):
        scripts = dist._storage_path(staged / directory)
        if scripts.is_dir():
            for name in ('websockets', 'websockets.exe'):
                entry = dist._storage_path(scripts / name)
                if entry.is_file():
                    entry.unlink()
            scripts.rmdir()
    if {path.name for path in staged.iterdir()} != set(TRANSPORT_DIRS):
        raise ValueError('Unexpected contents in the staged Codex transport')
    files, directories = {}, []
    for path in staged.rglob('*'):
        dist._storage_path(path)
        name = relative_site + '/' + path.relative_to(staged).as_posix()
        if path.is_dir():
            directories.append(name)
        else:
            files[name] = _entry(path)
        if len(files) + len(directories) > 1024:
            raise ValueError('Staged Codex transport exceeds its file limit')
    if not all(relative_site + '/' + name in files for name in ('websockets/asyncio/server.py', TRANSPORT_DIRS[1] + '/METADATA')):
        raise ValueError('Incomplete staged Codex transport')
    return files, sorted(directories)


def include_transport(plan: dict, data_root: Path) -> dict:
    """Keep the verified supplement available after the CLI receipts are removed."""
    path = dist._storage_path(data_root / TRANSPORT)
    value = dist._read_json(path)
    return {**_merge_transport(plan, value), 'transportReceipt': value}


def _merge_transport(plan: dict, value: dict) -> dict:
    """Check the restricted transport receipt before publishing or using it."""
    files, directories = value.get('files'), value.get('directories')
    if (set(value) != {'schema', 'receiptSha256', 'files', 'directories', 'seal'}
            or value != dist._migration_seal(value) or type(value['schema']) is not int or value['schema'] != 1
            or value['receiptSha256'] != plan['receiptSha256'] or not isinstance(files, dict)
            or not isinstance(directories, list) or not files or len(files) + len(directories) > 1024):
        raise ValueError('Invalid transport ownership record; files preserved')
    root = Path(plan['root'])
    relative_site = _transport_site(root).relative_to(root).as_posix()
    roots = tuple(relative_site + '/' + name for name in TRANSPORT_DIRS)
    prior = {name.casefold() for name in [*plan['files'], *plan['directories']]}
    for name in [*files, *directories]:
        if not isinstance(name, str):
            raise ValueError('Invalid transport ownership path')
        dist._relative(name)
        if (not any(name == root or name.startswith(root + '/') for root in roots)
                or name.casefold() in prior):
            raise ValueError('Transport ownership overlaps the existing runtime; files preserved')
        prior.add(name.casefold())
    for expected in files.values():
        if (not isinstance(expected, dict) or set(expected) != {'sha256', 'size'}
                or type(expected['size']) is not int or expected['size'] < 0
                or not isinstance(expected['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', expected['sha256'])):
            raise ValueError('Invalid transport fingerprint; files preserved')
    return {**plan, 'files': {**plan['files'], **files}, 'directories': plan['directories'] + directories}


def _finish_transport(data_root: Path, plan: dict, site: Path) -> None:
    """Resume an interrupted wheel publication by matching both directory identities."""
    from .project import _state_module
    state = _state_module()
    relative_site = site.relative_to(plan['root']).as_posix()
    pending = dist._storage_path(data_root / PENDING_TRANSPORT)
    record = dist._read_json(pending)
    stage, identities, value = record.get('stage'), record.get('identities'), record.get('receipt')
    if (set(record) != {'stage', 'identities', 'receipt', 'seal'} or record != dist._migration_seal(record)
            or not isinstance(stage, str) or not re.fullmatch(r'\.transport-[a-z0-9_]+', stage)
            or not isinstance(identities, dict) or set(identities) != set(TRANSPORT_DIRS) or not isinstance(value, dict)):
        raise ValueError('Invalid pending transport record; files preserved')
    _merge_transport(plan, value)
    receipt = dist._storage_path(data_root / TRANSPORT)
    if receipt.exists() and dist._read_json(receipt) != value:
        raise ValueError('Transport receipt changed; files preserved')
    staged = dist._storage_path(site / stage)
    for name in TRANSPORT_DIRS:
        source, target = dist._storage_path(staged / name), dist._storage_path(site / name)
        current = source if source.exists() else target
        info = current.stat()
        if (not current.is_dir() or not info.st_ino or identities[name] != [info.st_dev, info.st_ino]
                or source.exists() and os.path.lexists(target)):
            raise ValueError('Codex transport changed during setup; files preserved')
        for path, fingerprint in value['files'].items():
            if path.startswith(relative_site + '/' + name + '/'):
                relative = PurePosixPath(path).relative_to(relative_site, name)
                if _entry(dist._storage_path(current / relative)) != fingerprint:
                    raise ValueError('Codex transport files changed during setup; files preserved')
        if current == source:
            state.move_exclusive(source, target)
            state.sync_directory(site)
            state.sync_directory(staged)
    if not receipt.exists():
        dist._write_json(receipt, value, expected=None)
    if dist._read_json(receipt) != value:
        raise ValueError('Transport receipt changed; files preserved')
    if staged.exists():
        staged.rmdir()
    dist._guarded_metadata(pending, (json.dumps(record, indent=2, sort_keys=True) + '\n').encode(), None)


def prepare_transport(data_root: Path, root: Path) -> None:
    """Extend an existing, owned environment without adopting other package files."""
    import importlib
    from . import auto_relay
    root, data_root = dist._storage_path(root), dist._storage_path(data_root)
    with dist._lock(data_root):
        reference = record(root, data_root, attach=False)
        plan = inspect(reference, data_root)
        receipt = dist._storage_path(data_root / TRANSPORT)
        site = _transport_site(root)
        if Path(sys.prefix).resolve() != root / 'envs/harness' or not site.is_dir():
            raise ValueError('Python package directory does not match the dedicated runtime; files preserved')
        pending = dist._storage_path(data_root / PENDING_TRANSPORT)
        if pending.exists():
            _finish_transport(data_root, plan, site)
        if receipt.exists():
            include_transport(plan, data_root)
            auto_relay.dependency()
            return
        try:
            auto_relay.dependency()
            return
        except ValueError:
            pass
        if any(site.glob('websockets*.dist-info')) or os.path.lexists(site / 'websockets'):
            raise ValueError('Existing or incompatible Codex transport preserved; inspect the runtime')
        staged = Path(tempfile.mkdtemp(prefix='.transport-', dir=site))
        try:
            auto_relay.install_transport(target=staged)
            files, directories = _transport_files(staged, site.relative_to(root).as_posix())
            value = dist._migration_seal({'schema': 1, 'receiptSha256': reference['receiptSha256'],
                                          'files': files, 'directories': directories})
            _merge_transport(plan, value)
            record(root, data_root, attach=False, prepared=reference)
            identities = {}
            for name in TRANSPORT_DIRS:
                target = dist._storage_path(site / name)
                if os.path.lexists(target):
                    raise ValueError('Codex transport appeared during setup; existing files preserved')
                info = (staged / name).stat()
                identities[name] = [info.st_dev, info.st_ino]
            journal = dist._migration_seal({'stage': staged.name, 'identities': identities, 'receipt': value})
            dist._write_json(pending, journal, expected=None)
            _finish_transport(data_root, plan, site)
        except BaseException as exc:
            if not pending.exists() and staged.exists():
                raise ValueError(f'Could not prepare Codex transport; staging files preserved at {staged}') from exc
            raise
        importlib.invalidate_caches()
        auto_relay.dependency()


def _unregister_conda(plan: dict, *, previous=None) -> None:
    prefix = Path(plan['root']) / 'envs/harness'
    if prefix.exists():
        return
    path = dist._storage_path(plan['condaRegistration'])
    if not path.exists() or path.stat().st_size > 1024 * 1024:
        return
    before = path.read_bytes()
    lines = before.splitlines(keepends=True)
    owned = {prefix.resolve(), Path(previous or prefix).resolve()}
    after = b''.join(line for line in lines if Path(line.decode('utf-8').strip()).resolve() not in owned)
    if after != before:
        _replace_profile(path, before, after)


def _file(root: Path, relative: str) -> Path:
    # Check every parent, but leave the final symlink itself available for unlink.
    path = root / relative
    dist._storage_path(path.parent)
    return path


def cleanup(plan: dict) -> list[str]:
    """Unix permits unlinking the running interpreter; retain unknown/changed files."""
    transport = plan.get('transportReceipt')
    plan = inspect({'schema': 1, 'root': plan['root'], 'receiptSha256': plan['receiptSha256']}, Path(plan['dataRoot']))
    if transport is not None:
        plan = _merge_transport(plan, transport)
    root = dist._storage_path(plan['root'])
    previous = _runtime_binding(root, Path(plan['dataRoot'])).path(str(root / 'envs/harness'), reverse=True)
    remaining = []
    for name, expected in plan['files'].items():
        if name == MARKER:
            continue
        path = root / name
        try:
            path = _file(root, name)
            if not os.path.lexists(path):
                continue
            if _entry(path) != expected:
                raise ValueError('Changed runtime file')
            path.unlink()
        except (OSError, ValueError):
            remaining.append(str(path))
    for name in sorted((x for x in plan['directories'] if x != '.'), key=lambda x: len(Path(x).parts), reverse=True):
        try:
            dist._storage_path(root / name).rmdir()
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            remaining.append(str(root / name))
    if not remaining and set(p.name for p in root.iterdir()) == {MARKER, RECEIPT}:
        if _entry(root / RECEIPT).get('sha256') == plan['receiptSha256']:
            (root / RECEIPT).unlink()
            (root / MARKER).unlink()
            root.rmdir()
    else:
        remaining.append(str(root))
    try:
        _unregister_conda(plan, previous=previous)
    except (OSError, ValueError, UnicodeError):
        remaining.append(plan['condaRegistration'])
    return remaining


def _windows_command(script: Path, plan_hash: str) -> tuple[list[str], dict]:
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    environment = dict(os.environ, HARNESS_CLEANUP_SCRIPT=str(script), HARNESS_CLEANUP_PLAN=plan_hash,
                       HARNESS_CLEANUP_SOURCE=hashlib.sha256(script.read_bytes()).hexdigest())
    # Execute verified local source like the public bootstrap, without changing
    # execution policy. Paths are arguments through the environment, never code.
    command = '''$bytes = [IO.File]::ReadAllBytes($env:HARNESS_CLEANUP_SCRIPT)
$hasher = [Security.Cryptography.SHA256]::Create()
try { $digest = [BitConverter]::ToString($hasher.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant() }
finally { $hasher.Dispose() }
if ($digest -cne $env:HARNESS_CLEANUP_SOURCE) { throw 'Cleanup source changed' }
& ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($bytes))) -PlanSha256 $env:HARNESS_CLEANUP_PLAN -JobDirectory ([IO.Path]::GetDirectoryName($env:HARNESS_CLEANUP_SCRIPT)) -ScriptPath $env:HARNESS_CLEANUP_SCRIPT
'''
    return [str(shell), '-NoProfile', '-NonInteractive', '-Command', command], environment


def defer_windows_cleanup(plan: dict, source: bytes) -> str:
    """Use Windows PowerShell after the running Python/DLLs exit; no self-executing code from data."""
    job = Path(tempfile.mkdtemp(prefix='harness-codex-cleanup-'))
    (job / 'plan.json').write_text(json.dumps({**plan, 'waitPid': os.getpid()}), encoding='utf-8')
    script = job / 'cleanup.ps1'
    script.write_bytes(source)
    plan_hash = hashlib.sha256((job / 'plan.json').read_bytes()).hexdigest()
    command, environment = _windows_command(script, plan_hash)
    subprocess.Popen(command, env=environment,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
    return str(job)
