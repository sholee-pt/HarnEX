"""Opt-in structural retrieval; independent of generation and transaction contracts."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from types import SimpleNamespace

from .paths import checked_path, storage_location, project_root
from .locking import FileLock

PACKAGE_VERSION = '0.18.0'
OWNER = 'harness-graft-v1'
SKILL_PATH = '.agents/skills/harness-retrieval/SKILL.md'
SKILL = '''---
name: harness-retrieval
description: Find relevant code with the project's explicitly enabled local Graft index when broad or repeated code navigation would otherwise require many source reads. Use ordinary source reads for small known edits.
---

Use `harnex graft query "QUESTION" --project PROJECT_ROOT` only when code
navigation benefits from a structural index. Read the returned relevant source
before editing. Results are navigation hints, not complete dependency or behavior
proof. Do not infer data contracts, test success or permission from a graph.
On disabled, unavailable, incomplete or failed retrieval, continue with normal
search and source reads; do not retry repeatedly or block the user's task.
Do not build on every turn, inject the full graph, add agents, run Graft init,
enable telemetry or call a summarization model. The query refreshes changed
structural inputs on demand. No task requires Graft to be available.
'''
SKILL_HASH = hashlib.sha256(SKILL.encode()).hexdigest()
# Exact bundled skill before the HarnEX command rename; not arbitrary old hashes.
LEGACY_SKILL_HASH = '009074bb84f57de82c5b7ab108c73e405ab38aee298dfa75bcaaa972fa254d54'


class RetrievalSettingsError(ValueError):
    pass


def register(commands):
    parser = commands.add_parser('graft', help='Enable or use optional local structural code retrieval.')
    actions = parser.add_subparsers(dest='graft_action')
    parser.set_defaults(graft_action='status', project=Path.cwd())
    for name in ('enable', 'status', 'query', 'rebuild', 'disable', 'add', 'remove'):
        command = actions.add_parser(name)
        command.add_argument('--project', type=Path, default=Path.cwd())
        command.add_argument('--json', action='store_true', default=False)
        if name in {'enable', 'query', 'rebuild'}:
            command.add_argument('--timeout', type=float, default=120)
        if name == 'enable':
            command.add_argument('--package', type=Path, help='Use this installed package; otherwise prepare an isolated Linux runtime automatically.')
            command.add_argument('--node', default='node')
            command.add_argument('--adopt-skill', action='store_true', help='Adopt only a byte-identical legacy retrieval skill after changing hosts.')
        if name == 'query':
            command.add_argument('question')
            command.add_argument('--limit', type=int, default=6, help='Project hits (1-20); selected external sources share up to half as many additional hits. --max-chars bounds the combined text.')
            command.add_argument('--max-chars', type=int, default=12000)
        if name == 'add':
            command.add_argument('source', type=Path, help='Explicit external code file/directory; no project ancestors.')
            command.add_argument('--name', required=True, help='Stable source label: lowercase letters, digits and hyphens.')
        if name == 'remove':
            command.add_argument('name', help='External source label shown by graft status.')


def _save(path, value):
    data = (json.dumps(value, indent=2) + '\n').encode()
    if path.exists() and path.read_bytes() == data:
        return
    created = None
    try:
        path.parent.mkdir(parents=True)
        info = path.parent.stat()
        created = (info.st_dev, info.st_ino)
    except FileExistsError:
        pass
    name = None
    try:
        fd, name = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.replace(name, path)
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)
        if created is not None:
            try:
                info = path.parent.stat()
                if (info.st_dev, info.st_ino) == created:
                    path.parent.rmdir()  # Only our still-empty directory after a failed save.
            except OSError:
                pass


def _load(path):
    if not path.exists():
        return None
    if not path.is_file():
        raise RetrievalSettingsError(f'Retrieval settings must be a regular file; files were preserved: {path}')
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RetrievalSettingsError(f'Retrieval settings are invalid or unowned; files were preserved. Invalid JSON: {path}') from exc
    if (not isinstance(value, dict) or value.get('owner') != OWNER
            or type(value.get('enabled')) is not bool
            or not all(isinstance(value.get(name), str) and (value[name] or not value['enabled']) for name in ('package', 'node'))
            or any(name in value and type(value[name]) is not bool for name in ('disabledByUser', 'skillOwned'))):
        raise RetrievalSettingsError(f'Retrieval settings are invalid or unowned; files were preserved. Invalid owner or fields: {path}')
    if value.get('skillHash') not in (SKILL_HASH, LEGACY_SKILL_HASH):
        raise RetrievalSettingsError(f'Retrieval settings are invalid or unowned; files were preserved. Unsupported skill hash: {path}')
    from .graft_sources import valid_sources, valid_kinds
    sources = valid_sources(value.get('externalSources', {}))
    valid_kinds(sources, value.get('externalSourceKinds', {}))
    return value


def _settings_lock(folder):
    return FileLock(checked_path(folder.parent / '.locks' / (folder.name + '.lock')), timeout=1)


def _settings_or_new(path):
    settings = _load(path)
    if settings is None:
        if path.parent.exists():
            raise ValueError('Unowned retrieval directory already exists; files were preserved.')
        settings = {'owner': OWNER, 'enabled': False, 'package': '', 'node': '',
                    'skillHash': hashlib.sha256(SKILL.encode()).hexdigest(), 'skillOwned': False,
                    'disabledByUser': False}
    return settings


def _check_skill(skill, settings):
    """Return the exact owned bytes to compare at publication."""
    checked_path(skill)
    if not skill.exists():
        return None
    before = skill.read_bytes()
    if not settings.get('skillOwned', True) or hashlib.sha256(before).hexdigest() not in (settings['skillHash'], SKILL_HASH):
        raise ValueError('Existing retrieval skill is user-owned or modified; it was preserved.')
    return before


def retrieval_ready(root, settings):
    """Recheck the owned local skill before work that can disclose a query."""
    if not settings or not settings['enabled'] or not settings.get('skillOwned', True) or settings['skillHash'] != SKILL_HASH:
        return False
    skill = checked_path(root / SKILL_PATH)
    if not skill.is_file():
        return False
    expected = SKILL.encode()
    with skill.open('rb') as stream:
        return stream.read(len(expected) + 1) == expected


def _replace_skill(skill, before, after, *, restore=None):
    """Keep intervening edits when migrating, rolling back or removing a skill."""
    from .distribution import _guarded_metadata
    return _guarded_metadata(skill, before, after, restore=restore)


def _record_skill(root):
    from .workspace_context import record_retrieval
    try:
        record_retrieval(root, hashlib.sha256(SKILL.encode()).hexdigest())
    except (OSError, ValueError):
        pass  # Optional relocation metadata must not invalidate a completed setup.


def home():
    return storage_location(os.environ.get('HARNESS_GRAFT_HOME', str(Path.home() / '.local/share/harness-codex-retrieval')))


def legacy_storage(root):
    # Opt-in and executable provenance belong to the current user, not a cloned
    # project's editable files. Graphs remain disposable and separate from manifests.
    base = home()
    identity = hashlib.sha256(os.path.normcase(str(project_root(root))).encode()).hexdigest()
    location = base / identity
    if os.name == 'nt' and len(str(location)) >= 160:
        # Leave room for the host, instance, locks and atomic writes below this path.
        from .project import _state_module
        location = _state_module().io_path(location)
    return checked_path(location)


def host_key():
    identity = [platform.system(), socket.gethostname(), str(getattr(os, 'getuid', lambda: '')())]
    if platform.system() == 'Linux':
        try:
            identity.append(Path('/etc/machine-id').read_text().strip())
        except OSError:
            pass
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def host_storage(root):
    """Locate path-only preferences from releases before directory binding."""
    return checked_path(legacy_storage(root) / 'hosts' / host_key())


def storage(root):
    """Separate a replacement directory from the previous occupant of its path."""
    info = project_root(root).stat()
    if not info.st_ino:
        raise RetrievalSettingsError('Cannot establish project folder identity. Use ordinary source search.')
    birth = getattr(info, 'st_birthtime_ns', info.st_ctime_ns if os.name == 'nt' else None)
    identity = hashlib.sha256(json.dumps([info.st_dev, info.st_ino, birth]).encode()).hexdigest()
    return checked_path(legacy_storage(root) / 'instances' / host_key()[:24] / identity[:32])


def previous_workspace(root, folder):
    """Never inherit positive consent or caches from another or unverified instance."""
    if any((base / name).exists() for base in (host_storage(root), legacy_storage(root))
           for name in ('settings.json', 'jev/state.json')):
        return True
    return folder.parent.is_dir() and any(item != folder and len(item.name) == 32 for item in folder.parent.iterdir())


def _check_workspace(root, folder):
    """Fence slow index builds and optional follow-up work against folder replacement."""
    if storage(root) != folder:
        raise RetrievalSettingsError('Project directory changed. Review the current project and run graft enable again.')


def automatic(root, source_root, *, disabled=False):
    """Init convenience; unchanged enabled setups never scan/rebuild here."""
    folder = storage(root)
    settings = _load(checked_path(folder / 'settings.json'))
    if not disabled and settings is None:
        if previous_workspace(root, folder):
            return {'state': 'disabled', 'guidance': 'Project identity changed or is unverified. Review this folder and run harnex graft enable to opt in again.'}
    if not disabled and settings:
        if settings.get('disabledByUser', not settings['enabled']):
            return {'state': 'disabled', 'guidance': 'Explicit Graft opt-out preserved.'}
        skill = checked_path(root / SKILL_PATH)
        if settings['enabled'] and not skill.is_file():
            return {'state': 'disabled', 'guidance': 'Retrieval skill missing. Review this folder and run harnex graft enable to restore it.'}
        if retrieval_ready(root, settings):
            _record_skill(root)
            return {'state': 'enabled', 'guidance': 'Existing setup reused; retrieval refreshes only when queried.'}
    args = SimpleNamespace(project=root, graft_action='disable' if disabled else 'enable',
                           package=Path(settings['package']) if settings and settings['package'] else None,
                           node=settings['node'] if settings and settings['node'] else 'node', timeout=120, json=False)
    return execute(args, source_root, expected_folder=folder)


def _invoke(source_root, root, cache, settings, action, *, timeout, question='', limit=6, max_chars=12000, advice=False):
    cache = checked_path(cache)
    package = Path(settings['package'])
    metadata = json.loads((package / 'package.json').read_text(encoding='utf-8'))
    if not isinstance(metadata, dict) or metadata.get('name') != '@nanonets/graft' or metadata.get('version') != PACKAGE_VERSION:
        raise ValueError(f'This adapter is reviewed for @nanonets/graft {PACKAGE_VERSION}; ordinary code search remains available.')
    # Reject cache links before passing a writable directory to an external library.
    for path in cache.rglob('*') if cache.exists() else ():
        checked_path(path)
    env = os.environ.copy()
    env.update(DO_NOT_TRACK='1', GRAFT_NO_GITIGNORE='1', GRAFT_NO_IGNORE='1', GRAFT_NO_SEED='1', GRAFT_NO_REFRESH='0')
    request = {'package': str(package), 'root': str(root), 'cache': str(cache), 'action': action,
               'question': question, 'limit': limit, 'maxChars': max_chars, 'advice': advice}
    with subprocess.Popen([settings['node'], str(source_root / 'harness_cli/graft_bridge.mjs')],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding='utf-8', env=env, cwd=source_root) as process:
        try:
            stdout, stderr = process.communicate(json.dumps(request), timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            process.kill()
            process.communicate()
            lock = checked_path(cache / '.cache/.sync.lock')
            try:
                if json.loads(lock.read_text())['pid'] == process.pid:
                    lock.unlink()
            except (OSError, ValueError, KeyError):
                pass
            raise
        if process.returncode:
            raise ValueError('Graft retrieval unavailable; use ordinary source search. ' + stderr.strip()[-1500:])
    result = json.loads(stdout)
    if not isinstance(result, dict) or result.get('adapter') != OWNER:
        raise ValueError('Unsupported Graft response; use ordinary source search.')
    return result


def execute(args, source_root, *, expected_folder=None):
    root = project_root(args.project)
    if not root.is_dir() or any(part.casefold() == '.git' for part in root.parts):
        raise ValueError('--project must be an existing project directory outside Git metadata.')
    folder = storage(root)
    if expected_folder is not None and folder != expected_folder:
        raise RetrievalSettingsError('Project directory changed during automatic retrieval setup.')
    state_path = checked_path(folder / 'settings.json')
    cache = checked_path(folder / 'graph')
    skill = checked_path(root / SKILL_PATH)
    settings = _load(state_path)
    action = args.graft_action
    if action == 'status':
        result = {'enabled': bool(settings and settings['enabled']), 'provider': 'graft',
                  'indexed': (cache / 'harness-ready.json').is_file(), 'mode': 'local-structural',
                  'skillInstalled': bool(settings and settings.get('skillOwned', True) and skill.is_file() and skill.read_bytes() == SKILL.encode())}
        result['skillUpgradeRequired'] = bool(settings and settings['skillHash'] != SKILL_HASH)
        result['ready'] = result['enabled'] and result['skillInstalled'] and not result['skillUpgradeRequired']
        if result['enabled'] and not result['ready']:
            result['guidance'] = 'Review the missing, changed or outdated retrieval skill before running harnex graft enable.'
        result['externalSources'] = (settings or {}).get('externalSources', {})
        result['externalSourceKinds'] = (settings or {}).get('externalSourceKinds', {})
        pending = sorted(result['externalSources'].keys() - result['externalSourceKinds'].keys())
        if pending:
            result['externalWarning'] = 'Review and repeat harnex graft add to confirm the source type for: ' + ', '.join(pending)
        if settings is None and previous_workspace(root, folder):
            result['guidance'] = 'Prior settings were preserved separately. Review this folder and run harnex graft enable before registering sources again.'
    elif action in {'add', 'remove'}:
        from .graft_sources import select, collect, valid_sources
        with _settings_lock(folder):
            _check_workspace(root, folder)
            settings = _settings_or_new(state_path)
            if not settings['enabled']:
                raise ValueError('Enable project retrieval before registering external sources.')
            sources = dict(settings.get('externalSources', {}))
            kinds = dict(settings.get('externalSourceKinds', {}))
            if action == 'add':
                selected = select(root, args.source)
                if args.name in sources and sources[args.name] != str(selected):
                    raise ValueError('This source label is already bound; remove it before selecting a different source.')
                sources[args.name] = str(selected)
                kinds[args.name] = 'directory' if selected.is_dir() else 'file'
                valid_sources(sources)
                collect(root, sources, kinds=kinds, registering=args.name)
            else:
                if args.name not in sources:
                    raise ValueError('Unknown external source label.')
                sources.pop(args.name)
                kinds.pop(args.name, None)
            settings['externalSources'] = sources
            settings['externalSourceKinds'] = kinds
            settings['revision'] = uuid.uuid4().hex
            _save(state_path, settings)
        result = {'state': 'registered' if action == 'add' else 'removed', 'externalSources': sources,
                  'guidance': 'Only registered sources are queried. External snapshots refresh on the next query; originals are never modified.'}
    elif action == 'disable':
        with _settings_lock(folder):
            _check_workspace(root, folder)
            settings = _settings_or_new(state_path)
            original = skill.stat() if settings.get('skillOwned', True) and skill.is_file() else None
            before = skill.read_bytes() if original is not None else None
            remove_skill = before is not None and hashlib.sha256(before).hexdigest() in (settings['skillHash'], SKILL_HASH)
            if settings['enabled'] or not settings.get('disabledByUser'):
                settings['revision'] = uuid.uuid4().hex
            settings['enabled'] = False
            settings['disabledByUser'] = True
            _save(state_path, settings)
            # The host-local settings lock cannot exclude edits on another mount.
            current = skill.stat() if remove_skill and checked_path(skill).is_file() else None
            if (current is not None and os.path.samestat(current, original) and current.st_mtime_ns == original.st_mtime_ns
                    and current.st_size == original.st_size and skill.read_bytes() == before):
                _replace_skill(skill, before, None)
                settings['skillOwned'] = False
                _save(state_path, settings)
        result = {'state': 'disabled', 'enabled': False, 'cache': 'preserved', 'projectFiles': 'preserved'}
    else:
        if (not 0 < args.timeout <= 240 or not 1 <= getattr(args, 'limit', 6) <= 20
                or not 512 <= getattr(args, 'max_chars', 12000) <= 64000):
            raise ValueError('Retrieval limits must be timeout 0-240s, results 1-20, characters 512-64000.')
        if action == 'enable':
            with _settings_lock(folder):
                _check_workspace(root, folder)
                previous = _settings_or_new(state_path)
                from .workspace_context import retrieval_owned
                legacy = _load(checked_path(legacy_storage(root) / 'settings.json'))
                prior = _load(checked_path(host_storage(root) / 'settings.json')) if not previous.get('skillOwned', True) else None
                digest = hashlib.sha256(skill.read_bytes()).hexdigest() if skill.is_file() else None
                if (digest in (SKILL_HASH, LEGACY_SKILL_HASH)
                        and (getattr(args, 'adopt_skill', False) or retrieval_owned(root, digest)
                             or any(record and record.get('skillOwned', True) and record['skillHash'] == digest
                                    for record in (legacy, prior)))):
                    previous['skillOwned'] = True
                    previous['skillHash'] = digest
                _check_skill(skill, previous)
                # Reserve a retryable first setup before slow external work. A
                # newer opt-out changes this receipt and cannot be overwritten.
                _save(state_path, previous)
            if args.package is None:
                from .graft_setup import prepare
                args.node, args.package = prepare(checked_path(home() / 'hosts' / host_key()), PACKAGE_VERSION)
            node = shutil.which(os.path.expanduser(args.node))
            if node is None:
                raise ValueError('Node.js 20 or newer is required only for optional Graft retrieval.')
            settings = {'owner': OWNER, 'enabled': True, 'package': str(args.package.expanduser().resolve()),
                        'node': node, 'skillHash': hashlib.sha256(SKILL.encode()).hexdigest(), 'disabledByUser': False, 'skillOwned': True}
            if 'externalSources' in previous:
                settings['externalSources'] = previous['externalSources']
            if 'externalSourceKinds' in previous:
                settings['externalSourceKinds'] = previous['externalSourceKinds']
            if 'revision' in previous:
                settings['revision'] = previous['revision']
        elif not settings or not settings['enabled']:
            raise ValueError('Graft is disabled for this project; continue with ordinary source search.')
        else:
            _check_skill(skill, settings)
            if not skill.is_file() or settings['skillHash'] != SKILL_HASH:
                raise ValueError('Retrieval skill missing or outdated. Review this folder and run harnex graft enable.')
        if action == 'query' and (not args.question.strip() or len(args.question) > 8000 or '\0' in args.question):
            raise ValueError('Retrieval question must contain 1-8000 characters without NUL.')
        from . import jev
        advice = action == 'query' and jev.enabled(root)
        started = time.monotonic()
        limit = getattr(args, 'limit', 6)
        _check_workspace(root, folder)
        result = _invoke(source_root, root, cache, settings, action,
                         timeout=args.timeout, question=getattr(args, 'question', ''),
                         limit=limit, max_chars=getattr(args, 'max_chars', 12000), advice=advice)
        _check_workspace(root, folder)
        candidates = result.pop('candidates', None)
        if advice:
            try:
                with _settings_lock(folder):
                    _check_workspace(root, folder)
                    current = _load(state_path)
                    observation = (jev.advise(root, args.question, candidates) if current == settings and retrieval_ready(root, current)
                                   else {'state': 'preferences-changed'})
            except (OSError, ValueError):
                observation = {'state': 'unavailable'}
            result['jev'] = observation
            if observation.get('mode') == 'suggest':
                order = ', '.join(str(int(key[1:]) + 1) for key in observation['suggestedOrder'])
                hint = f'[Jev suggested reading order: original hits {order}. Verify source; all hits retained.]\n'
                if len(hint) + len(result['text']) <= args.max_chars:
                    result['text'] = hint + result['text']
        if action == 'enable':
            with _settings_lock(folder):
                _check_workspace(root, folder)
                current = _load(state_path)
                if current != previous:
                    return {'state': 'superseded', 'enabled': bool(current and current['enabled']),
                            'guidance': 'A newer retrieval preference was preserved; this build did not change it.'}
                before = _check_skill(skill, current)
                skill.parent.mkdir(parents=True, exist_ok=True)
                created = None
                replaced = None
                original = skill.stat() if before is not None else None
                try:
                    if before is None:
                        with skill.open('x', encoding='utf-8', newline='\n') as stream:
                            metadata = os.fstat(stream.fileno())
                            created = (metadata.st_dev, metadata.st_ino)
                            stream.write(SKILL)
                    elif before != SKILL.encode():
                        replaced = _replace_skill(skill, before, SKILL.encode())
                    _save(state_path, settings)
                except BaseException:
                    if replaced is not None:
                        try:
                            checked_path(skill)
                            if os.path.samestat(skill.stat(), replaced) and skill.read_bytes() == SKILL.encode() and _load(state_path) == current:
                                _replace_skill(skill, SKILL.encode(), before, restore=original)
                        except (OSError, ValueError):
                            pass
                    if created is not None:
                        try:
                            checked_path(skill)
                            metadata = skill.stat()
                            if ((metadata.st_dev, metadata.st_ino) == created and skill.read_bytes() == SKILL.encode()
                                    and _load(state_path) == current):
                                _replace_skill(skill, SKILL.encode(), None)
                        except (OSError, ValueError):
                            pass
                    raise
                result.update(state='enabled', enabled=True)
            _record_skill(root)
        if action == 'query' and settings.get('externalSources'):
            from .graft_sources import query
            # The same project settings lock serializes registration and snapshot refresh.
            # External snippets never enter Jev's separately enabled network advice.
            try:
                with _settings_lock(folder):
                    _check_workspace(root, folder)
                    if _load(state_path) != settings or not retrieval_ready(root, settings):
                        raise ValueError('Retrieval preferences changed during the query; repeat if needed.')
                    remaining = args.timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        raise TimeoutError('Primary retrieval exhausted the query deadline.')
                    result = query(args, source_root, root, folder, settings, result, timeout=remaining)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                result['externalWarning'] = str(exc)
                notice = '\n[External retrieval unavailable; use ordinary reads of the selected source.]'
                if len(result['text']) + len(notice) <= args.max_chars:
                    result['text'] += notice
    if action == 'query':
        _check_workspace(root, folder)
        external_limit = max(1, args.limit // 2) if settings.get('externalSources') else 0
        result['limits'] = {'projectHits': args.limit, 'externalHits': external_limit,
                            'totalHits': args.limit + external_limit, 'characters': args.max_chars}
    return result


def run(args, source_root):
    result = execute(args, source_root)
    action = args.graft_action
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif action == 'query':
        print(result['text'])
        if result.get('externalWarning'):
            print('External retrieval warning: ' + result['externalWarning'], file=sys.stderr)
    else:
        print('Graft: ' + action)
        for key, value in result.items():
            if key != 'adapter':
                print(f'  {key}: {value}')
    return 0
