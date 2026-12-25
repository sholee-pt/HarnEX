"""Independently updated, unmodified official Linux and Windows Codex packages."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

from . import distribution as dist, native_package as package, release_updates as releases

REPOSITORY = 'openai/codex'
POINTER = 'official-codex.json'
ENTRYPOINTS = {'x86_64-unknown-linux-musl': 'bin/codex', 'aarch64-unknown-linux-musl': 'bin/codex',
               'x86_64-pc-windows-msvc': 'bin/codex.exe'}


def target():
    """Resolve the official package for the running OS and architecture."""
    system = platform.system()
    machine = {'amd64': 'x86_64', 'x86_64': 'x86_64', 'aarch64': 'aarch64', 'arm64': 'aarch64'}.get(platform.machine().lower())
    if machine and system == 'Linux':
        return machine + '-unknown-linux-musl'
    if machine == 'x86_64' and system == 'Windows':
        return 'x86_64-pc-windows-msvc'
    raise ValueError('No verified official Codex package for this platform. Use --no-codex-integration.')


def release_version(value):
    tag = value.get('tag_name', '')
    if value.get('draft') or value.get('prerelease') or not re.fullmatch(r'rust-v[0-9]+\.[0-9]+\.[0-9]+', tag):
        raise ValueError('Official Codex release must be a published stable version')
    return tag.removeprefix('rust-v')


def read(data_root):
    root = dist._storage_path(data_root)
    pointer = dist._storage_path(root / POINTER)
    if not pointer.exists():
        return None
    state = dist._read_json(pointer)
    if not isinstance(state, dict) or not isinstance(state.get('target'), str):
        raise ValueError('Invalid official Codex pointer; preserve installation')
    legacy = set(state) == {'schema', 'version', 'target'} and state.get('schema') == 1
    native = set(state) == {'schema', 'version', 'target', 'mode'} and state.get('schema') == 2 and state.get('mode') == 'native'
    if (not (legacy or native)
            or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', str(state['version']))
            or state['target'] not in ENTRYPOINTS):
        raise ValueError('Invalid official Codex pointer; preserve installation')
    return state


def directory(root, state):
    return dist._storage_path(Path(root) / 'official-codex' / state['version'] / state['target'])


def verify(folder, *, platform_target=None, version=None):
    """Check the whole release and bind its executable to the selected target."""
    receipt = dist._read_json(folder / 'harness-ui.json')
    platform_target = platform_target or folder.name
    if (not isinstance(receipt, dict) or receipt.get('schema') != 1 or receipt.get('owner') != 'harness-official-codex'
            or platform_target not in ENTRYPOINTS or receipt.get('target') != platform_target
            or receipt.get('version') != (version or folder.parent.name)):
        raise ValueError('Unowned official Codex package preserved')
    files, directories = package.inventory(folder)
    if files != receipt.get('files') or sorted(directories) != receipt.get('directories') or ENTRYPOINTS[platform_target] not in files:
        raise ValueError('Modified official Codex package preserved')
    return receipt


def binary(root):
    state = read(root)
    if state is None:
        raise ValueError('Official Codex has not been installed; run harnex config')
    if state['target'] != target():
        raise ValueError('Official Codex is for a different platform. Run codex update to install the matching package.')
    folder = directory(root, state)
    verify(folder)
    return folder / ENTRYPOINTS[state['target']]


def check(root, *, timeout=5):
    state = read(root)
    release = releases.metadata(REPOSITORY, 'releases/latest', timeout=timeout)
    version = release_version(release)
    newer = state is None or dist._version(version) > dist._version(state['version']) or state['target'] != target()
    return {'updateAvailable': newer, 'currentVersion': state['version'] if state else None,
            'availableVersion': version, 'release': release}


def prepare_home(*, create=True):
    """Validate an explicit Codex home, creating missing directories only after approval."""
    from .paths import storage_location
    value = os.environ.get('CODEX_HOME')
    if not value:
        return None
    path = Path(value)
    if '..' in path.parts or any(part.rstrip(' .').casefold() == '.git' for part in path.parts):
        raise ValueError('CODEX_HOME must not contain parent traversal or Git metadata')
    for parent in path.parents:
        if os.path.lexists(parent) and not parent.is_dir():
            raise ValueError('CODEX_HOME contains a file or broken directory alias')
    home = dist._storage_path(storage_location(path.absolute()))
    if not home.exists() and not path.is_absolute():
        raise ValueError('Use an absolute CODEX_HOME path for a new directory')
    if create and not home.exists():
        for directory in reversed((home, *home.parents)):
            if not directory.exists():
                dist._storage_path(directory).mkdir(mode=0o700, exist_ok=True)
    if home.exists() and not home.is_dir():
        raise ValueError('CODEX_HOME must name a directory')
    for name in ('config.toml', 'hooks.json', 'harness-maintenance-hooks.json'):
        dist._storage_path(home / name)
    return home


def install(root, *, selected=None, native_fallback=None, prefer_auto=False):
    """Probe missing user homes in isolation until the candidate is accepted."""
    home = prepare_home(create=False)
    if home is not None and not home.exists():
        with tempfile.TemporaryDirectory(prefix='harness-codex-probe-') as temporary:
            return _install(root, selected, native_fallback, prefer_auto, probe_home=temporary)
    return _install(root, selected, native_fallback, prefer_auto)


def _install(root, selected, native_fallback, prefer_auto, *, probe_home=None):
    """Validate the official package before activating it and preparing the selected home."""
    from .codex_entry import compatible
    root = dist._storage_path(root)
    before = read(root)
    selected = selected or check(root)
    options = {'codex_home': probe_home} if probe_home is not None else {}
    if before and not selected['updateAvailable']:
        executable = binary(root)
        if prefer_auto and before.get('mode') == 'native':
            compatible(executable, (), **options)
            with dist._lock(root):
                if read(root) != before:
                    raise ValueError('Official Codex changed during compatibility checking; retry')
                prepare_home()
                dist._write_json(root / POINTER, {name: before[name] for name in ('version', 'target')} | {'schema': 1})
        else:
            prepare_home()
        return executable
    release = selected['release']
    version, platform_target = release_version(release), target()
    entry = ENTRYPOINTS[platform_target]
    if before and dist._version(version) < dist._version(before['version']):
        raise ValueError('Official Codex downgrade refused')
    value = releases.asset(release, 'codex-package-' + platform_target + '.tar.gz', REPOSITORY)
    state = {'schema': 1, 'version': version, 'target': platform_target}
    if before and before.get('mode') == 'native' and not prefer_auto:
        state.update(schema=2, mode='native')
    destination = directory(root, state)
    def probe(executable):
        if state.get('mode') == 'native':
            return
        try:
            compatible(executable, (), **options)
        except (OSError, ValueError, ImportError, TimeoutError, subprocess.SubprocessError) as error:
            if native_fallback is None or native_fallback(version, error) is not True:
                raise
            state.update(schema=2, mode='native')
    with tempfile.TemporaryDirectory(prefix='harness-official-codex-') as temporary:
        temporary = Path(temporary).resolve()
        archive = temporary / 'codex.tar.gz'
        releases.download(value, archive)
        unpacked = temporary / 'package'
        package.extract(archive, unpacked)
        executable = unpacked / entry
        if not executable.is_file():
            raise ValueError('Official package has no Codex entry point')
        # Prove the packaged executable can start before switching the pointer.
        env = {**os.environ, 'CODEX_HOME': probe_home} if probe_home is not None else None
        actual = subprocess.run([str(executable), '--version'], capture_output=True, text=True, timeout=10, check=True, env=env)
        if actual.stdout.strip() != 'codex-cli ' + version:
            raise ValueError('Official binary version differs from release metadata')
        files, directories = package.inventory(unpacked)
        dist._write_json(unpacked / 'harness-ui.json', {'schema': 1, 'owner': 'harness-official-codex',
            'version': version, 'target': platform_target, 'archiveSha256': value['digest'][7:],
            'files': files, 'directories': sorted(directories)})
        with dist._lock(root):
            if read(root) != before:
                raise ValueError('Official Codex changed during download; retry')
            if destination.exists():
                saved = verify(destination)
                if saved.get('archiveSha256') != value['digest'][7:] or saved['files'] != files:
                    raise ValueError('Existing official Codex package differs from the selected release')
                probe(destination / entry)
                prepare_home()
            else:
                created = [path for path in (destination.parent.parent, destination.parent) if not path.exists()]
                destination.parent.mkdir(parents=True, exist_ok=True)
                staging = Path(tempfile.mkdtemp(prefix='.pending-', dir=destination.parent))
                try:
                    shutil.copytree(unpacked, staging, dirs_exist_ok=True)
                    verify(staging, platform_target=platform_target, version=version)
                    # An unsupported adapter needs an explicit native-only choice.
                    probe(staging / entry)
                    prepare_home()
                    os.replace(staging, destination)
                finally:
                    if staging.exists():
                        shutil.rmtree(staging)
                    for path in reversed(created):
                        try:
                            path.rmdir()
                        except OSError:
                            pass
            dist._write_json(root / POINTER, state)
    return destination / entry


def removal_files(root):
    root = dist._storage_path(root)
    state = read(root)
    files = {root / POINTER: package.fingerprint(root / POINTER)} if state else {}
    base = dist._storage_path(root / 'official-codex')
    if base.exists():
        for version in base.iterdir():
            if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version.name):
                raise ValueError('Unrecognized official Codex directory preserved')
            for folder in dist._storage_path(version).iterdir():
                if folder.name not in ENTRYPOINTS:
                    raise ValueError('Unrecognized official Codex target preserved')
                receipt = verify(dist._storage_path(folder))
                files.update({folder / name: value for name, value in receipt['files'].items()})
                files[folder / 'harness-ui.json'] = package.fingerprint(folder / 'harness-ui.json')
    return files
