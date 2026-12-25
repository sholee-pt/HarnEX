"""Owned Codex resolution, including migration from legacy native packages."""
from __future__ import annotations

import os
import json
from pathlib import Path
import shutil
import re
import sys

from . import distribution as dist, native_package, native_ui, integration_path

RECEIPT = 'codex-integration.json'


def read(data_root):
    root = dist._storage_path(data_root)
    path = dist._storage_path(root / RECEIPT)
    if not path.exists():
        return None
    value = dist._read_json(path)
    if (not isinstance(value, dict) or set(value) != {'schema', 'owner', 'version', 'directory', 'original', 'mode', 'files'}
            or value['schema'] not in {1, 2} or value['owner'] != 'harness-codex-native'
            or not isinstance(value['mode'], str) or value['mode'] not in {'manual', 'auto'}
            or not isinstance(value['version'], str) or not isinstance(value['directory'], str)
            or not isinstance(value['files'], dict) or len(value['files']) > 256):
        raise ValueError('Invalid native Codex ownership receipt; preserve the installation')
    dist._version(value['version'])
    directory = dist._storage_path(value['directory'])
    expected = root / 'native-ui' / ('v' + value['version'])
    if value['schema'] == 2 and directory != root / 'codex-bin':
        raise ValueError('Official Codex entry points outside HarnEX storage')
    if value['schema'] == 1 and (directory.parent.parent != expected or directory.name != 'bin' or directory.parent.name not in native_package.TARGETS):
        raise ValueError('Native Codex receipt points outside its owned package')
    if value['original'] is not None and (not isinstance(value['original'], str) or not Path(value['original']).is_absolute()
                                          or Path(value['original']).is_relative_to(root)):
        raise ValueError('Original Codex must remain outside HarnEX storage')
    for relative, digest in value['files'].items():
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Invalid native routing settings fingerprint')
        relative = native_package.relative(relative)
        path = dist._storage_path(root / relative)
        current = value['schema'] == 2 and relative in {'codex-bin/codex', 'codex-bin/codex.cmd', 'codex-relay.json'}
        if not current and (path.parent.parent != root / 'native-ui' or not path.parent.name.startswith('v')
                or path.name not in {platform + '.routing.json' for platform in native_package.TARGETS}):
            raise ValueError('Unrecognized native routing sidecar in receipt')
        if path.stat().st_size > 16384 or native_package.fingerprint(path)['sha256'] != digest:
            raise ValueError('Modified native routing settings preserved; run doctor')
    sidecar = directory.parent.with_name(directory.parent.name + '.routing.json')
    if value['schema'] == 2:
        if not {'codex-bin/codex', 'codex-relay.json'} <= value['files'].keys():
            raise ValueError('Incomplete official Codex entry ownership')
        if os.name == 'nt' and 'codex-bin/codex.cmd' not in value['files']:
            raise ValueError('Missing Windows Codex launcher ownership')
    elif sidecar.relative_to(root).as_posix() not in value['files']:
        raise ValueError('Active native routing settings are not owned')
    return value


def original_codex(root, *, path=None):
    root = dist._storage_path(root)
    for directory in (path if path is not None else os.environ.get('PATH', '')).split(os.pathsep):
        if not directory:
            continue
        try:
            candidate = Path(directory).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if candidate == root or root in candidate.parents:
            continue
        found = shutil.which('codex', path=str(candidate))
        if found:
            try:
                resolved = Path(found).resolve()
            except (OSError, RuntimeError):
                continue
            if resolved != root and root not in resolved.parents:
                return str(Path(found).absolute())
    return None


def install(data_root, source_root, *, archive=None, mode=None, profiles=None, home=None, registry=None):
    """Verify a complete package, then atomically register its direct executable."""
    from .main import version
    root, source_root = dist._storage_path(data_root), dist._storage_path(source_root)
    state = dist.installed_status(root)
    if state['version'] != version(source_root):
        raise ValueError('Install or update the managed HarnEX tool before configuring native integration')
    source_root = Path(state['sourceRoot'])
    previous = read(root)
    selected_mode = mode or (previous['mode'] if previous else 'manual')
    if selected_mode not in {'manual', 'auto'}:
        raise ValueError('Auto model preference must be manual or auto')
    if archive is None and sys.platform in {'linux', 'win32'}:
        return _official_install(root, state, previous, selected_mode, profiles, home, registry=registry)
    if previous and previous['schema'] == 2:
        raise ValueError('Cannot replace an official Codex integration with a legacy native archive')
    binary = native_ui.ensure(root, version(source_root), archive=archive)
    directory = binary.parent
    package_receipt = native_package.verify(directory.parent, version(source_root), directory.parent.name)
    if package_receipt.get('directIntegrationVersion') != 1:
        raise ValueError('This native package requires the retired HarnEX launcher; install the direct-integration package')
    script = source_root / 'harness_cli/native_router.py'
    sidecar = directory.parent.with_name(directory.parent.name + '.routing.json')
    settings = {'schema': 1, 'python': state['python'], 'script': str(script),
                'scriptSha256': native_package.fingerprint(script)['sha256'], 'mode': selected_mode, 'profiles': None}
    if profiles is not None:
        from .routing import read_json
        from .model_routing import choose
        profiles = dist._storage_path(profiles)
        choose('Validate routing preferences.', [], profiles=read_json(profiles))
        settings['profiles'] = str(profiles)
    elif previous:
        old_sidecar = Path(previous['directory']).parent.with_suffix('.routing.json')
        settings['profiles'] = dist._read_json(old_sidecar).get('profiles')
    with dist._lock(root):
        if read(root) != previous:
            raise ValueError('Native integration changed concurrently; retry')
        change = integration_path.plan(directory, previous=previous['directory'] if previous else None,
                                       home=home, registry=registry)
        files = dict(previous['files']) if previous else {}
        relative = sidecar.relative_to(root).as_posix()
        if sidecar.exists() and relative not in files:
            raise ValueError('Unowned native routing settings preserved')
        old_settings = sidecar.read_bytes() if sidecar.exists() else None
        receipt_path = root / RECEIPT
        old_receipt = receipt_path.read_bytes() if receipt_path.exists() else None
        written = {}
        try:
            if old_settings is None or dist._read_json(sidecar) != settings:
                written[sidecar] = ((json.dumps(settings, indent=2, sort_keys=True) + '\n').encode(), old_settings)
                dist._write_json(sidecar, settings)
            files[relative] = native_package.fingerprint(sidecar)['sha256']
            receipt = {'schema': 1, 'owner': 'harness-codex-native', 'version': version(source_root),
                       'directory': str(directory), 'original': previous['original'] if previous else original_codex(root),
                       'mode': selected_mode, 'files': files}
            if previous != receipt:
                from .installation_paths import record
                written[receipt_path] = ((json.dumps(record(receipt_path, receipt, reverse=True), indent=2, sort_keys=True) + '\n').encode(), old_receipt)
                dist._write_json(receipt_path, receipt)
            integration_path.apply(change, registry=registry)
        except BaseException:
            # PATH is the final operation; its compare-and-swap refuses concurrent edits.
            for path, (expected, before) in reversed(written.items()):
                current = dist._storage_path(path).read_bytes() if path.exists() else None
                if current == before:
                    continue
                if current != expected:
                    raise ValueError('Concurrent native settings edits preserved; review integration ownership with doctor')
                if before is None:
                    path.unlink()
                else:
                    from .shell import _replace_profile
                    _replace_profile(path, expected, before)
            raise
    return {'state': 'installed', 'version': receipt['version'], 'directory': str(directory),
            'originalCodex': receipt['original'], 'mode': selected_mode, 'path': integration_path.describe(change),
            'nextStep': 'Open a new terminal.' if os.name == 'nt' else 'Apply PATH: source ~/.bashrc',
            'runtimeDiscovery': 'not-tested'}


def status(data_root, *, verify_package=True):
    try:
        value = read(data_root)
        if value is None:
            return {'state': 'not-installed', 'runtimeDiscovery': 'not-tested'}
        directory = Path(value['directory'])
        if value['schema'] == 2:
            from . import official_codex
            official = official_codex.read(data_root)
            if official is None:
                raise ValueError('Official Codex installation record is missing')
            if verify_package:
                official_codex.binary(data_root)
            resolved = shutil.which('codex')
            entry = directory / ('codex.cmd' if os.name == 'nt' else 'codex')
            return {'state': 'configured' if resolved and Path(resolved).resolve() == entry else 'shell-refresh-or-path-review-required',
                    'version': dist.installed_status(data_root)['version'], 'codexVersion': official['version'],
                    'mode': official.get('mode', value['mode']), 'directory': str(directory), 'resolvedCodex': resolved,
                    'runtimeDiscovery': 'not-tested', 'distribution': 'official-prebuilt'}
        if verify_package:
            native_package.verify(directory.parent, value['version'], directory.parent.name)
        tool = dist.installed_status(data_root)
        settings = dist._read_json(directory.parent.with_suffix('.routing.json'))
        script = dist._storage_path(settings['script'])
        if native_package.fingerprint(script)['sha256'] != settings['scriptSha256']:
            raise ValueError('Native selector differs from the registered settings')
        resolved = shutil.which('codex')
        active = resolved is not None and Path(resolved).resolve().parent == directory
        state = ('upgrade-required' if tool['version'] != value['version'] else
                 'configured' if active else 'shell-refresh-or-path-review-required')
        return {'state': state,
                'version': value['version'], 'mode': value['mode'], 'directory': str(directory),
                'resolvedCodex': resolved, 'originalCodex': value['original'], 'runtimeDiscovery': 'not-tested'}
    except (OSError, ValueError, TypeError, KeyError) as error:
        return {'state': 'invalid', 'error': str(error), 'runtimeDiscovery': 'not-tested'}


def removal_files(data_root):
    root = dist._storage_path(data_root)
    value = read(root)
    if value is None:
        return {}
    files = {path: native_package.fingerprint(path) for path in [root / RECEIPT, *(root / name for name in value['files'])]}
    if (root / 'relay-sessions.json').exists():
        from .codex_entry import sessions
        sessions(root)
        files[root / 'relay-sessions.json'] = native_package.fingerprint(root / 'relay-sessions.json')
    return files


def _check_unmanaged_transport(root, python):
    """Refuse untracked installs when a dedicated runtime has lost its reference."""
    from . import footprint
    evidence = [root / name for name in (dist.RUNTIME_ACTIVATION, footprint.TRANSPORT, footprint.PENDING_TRANSPORT)]
    # A moved mount or interpreter symlink can leave different lexical paths
    # for the installed launcher and the Python process that would invoke pip.
    prefixes = {Path(sys.prefix)}
    for executable in (Path(python), Path(sys.executable)):
        for path in (executable, executable.resolve()):
            prefixes.add(path.parent.parent if path.parent.name.casefold() == 'bin' else path.parent)
    for prefix in prefixes | {path.resolve() for path in prefixes}:
        if prefix.name.casefold() == 'harness' and prefix.parent.name.casefold() == 'envs':
            evidence.extend(prefix.parent.parent / name for name in (footprint.MARKER, footprint.RECEIPT))
    for path in evidence:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise ValueError('Dedicated runtime is missing runtime.json; inspect its ownership records before adding Codex integration. Files preserved.')


def _official_install(root, state, previous, mode, profiles, home, *, registry=None):
    """Register the official adapter and retain the previous integration for safe migration."""
    from . import official_codex, auto_relay
    from .model_routing import choose
    from .routing import read_json
    from .installation_paths import binding, record, shell_entry
    if profiles is not None:
        profiles = dist._storage_path(profiles)
        choose('Validate routing preferences.', [], profiles=read_json(profiles))
    elif previous:
        old = root / 'codex-relay.json' if previous['schema'] == 2 else Path(previous['directory']).parent.with_suffix('.routing.json')
        profiles = dist._read_json(old).get('profiles')
    reference = dist._storage_path(root / 'runtime.json')
    if reference.exists():
        from .footprint import prepare_transport
        runtime = dist._read_json(reference).get('root')
        if not isinstance(runtime, str) or not Path(runtime).is_absolute():
            raise ValueError('Invalid runtime ownership reference; files preserved')
        prepare_transport(root, Path(runtime))
    else:
        _check_unmanaged_transport(root, state['python'])
        auto_relay.dependency(install=True)
    if official_codex.read(root) is None:
        from .presentation import Progress
        from .codex_entry import choose_native_install
        with Progress('Preparing the official Codex release') as progress:
            official_codex.install(root, native_fallback=lambda version, error: choose_native_install(version, error, progress=progress))
    else:
        official_codex.binary(root)
        official_codex.prepare_home()
    directory = root / 'codex-bin'
    settings = {'schema': 1, 'mode': mode, 'profiles': str(profiles) if profiles else None}
    content = {'codex-relay.json': (json.dumps(record(root / 'codex-relay.json', settings, reverse=True), indent=2, sort_keys=True) + '\n').encode()}
    if os.name == 'nt':
        import shlex
        from .installation_paths import windows_entry
        python = state['python']
        if any(c in python + str(root) for c in '%!\r\n"'):
            raise ValueError('Windows launcher paths contain unsupported shell characters')
        content['codex-bin/codex.cmd'] = windows_entry(root, directory, python, codex=True)
        content['codex-bin/codex'] = ('#!/bin/sh\nexec ' + shlex.quote(python) + ' -B ' + shlex.quote(str(root / 'launcher.py')) + ' _codex "$@"\n').encode()
    else:
        content['codex-bin/codex'] = shell_entry(root, directory, state['python'], ('_codex',))
    with dist._lock(root):
        if read(root) != previous:
            raise ValueError('Codex integration changed concurrently; retry')
        directory = dist._storage_path(directory)
        change = integration_path.plan(directory, previous=previous['directory'] if previous else None, home=home, registry=registry,
                                       previous_alias=binding(root).path(previous['directory'], reverse=True) if previous else None)
        files = dict(previous['files']) if previous else {}
        if directory.exists() and any(path.relative_to(root).as_posix() not in files for path in directory.iterdir()):
            raise ValueError('Unowned Codex entry preserved in ' + str(directory))
        for name in content:
            if (root / name).exists() and name not in files:
                raise ValueError('Unowned Codex entry preserved: ' + name)
        before = {root / name: ((root / name).read_bytes() if (root / name).exists() else None) for name in content}
        before[root / RECEIPT] = (root / RECEIPT).read_bytes() if previous else None
        written = {}
        created = not directory.exists()
        directory.mkdir(exist_ok=not created)
        try:
            from .shell import _replace_profile
            for name, data in content.items():
                path = root / name
                if before[path] != data:
                    _replace_profile(path, before[path] or b'', data)
                    written[path] = data
                if name.endswith('/codex'):
                    path.chmod(0o755)
                files[name] = native_package.fingerprint(path)['sha256']
            receipt = {'schema': 2, 'owner': 'harness-codex-native', 'version': state['version'], 'directory': str(directory),
                       'original': previous['original'] if previous else original_codex(root), 'mode': mode, 'files': files}
            data = (json.dumps(record(root / RECEIPT, receipt, reverse=True), indent=2, sort_keys=True) + '\n').encode()
            if before[root / RECEIPT] != data:
                dist._write_json(root / RECEIPT, receipt)
                written[root / RECEIPT] = data
            integration_path.apply(change, registry=registry)
        except BaseException:
            for path, expected in reversed(written.items()):
                if path.read_bytes() != expected:
                    raise ValueError('Concurrent Codex integration edits preserved')
                if before[path] is None:
                    path.unlink()
                else:
                    _replace_profile(path, expected, before[path])
            if created and not any(directory.iterdir()):
                directory.rmdir()
            raise
    return {'state': 'installed', 'version': state['version'], 'directory': str(directory), 'mode': (official_codex.read(root) or {}).get('mode', mode),
            'path': integration_path.describe(change), 'nextStep': 'Open a new terminal.' if os.name == 'nt' else 'Apply PATH: source ~/.bashrc',
            'runtimeDiscovery': 'not-tested', 'distribution': 'official-prebuilt'}
