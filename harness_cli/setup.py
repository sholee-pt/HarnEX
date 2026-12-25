"""Explicit reuse/reset choices for tool installation, separate from projects."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import stat

from . import distribution as dist


def prepare_integration(args, source_root):
    """Finish the managed integration before advertising conversation controls."""
    if args.no_modify_path or args.no_codex_integration or sys.platform not in {'linux', 'win32'}:
        return
    from .codex_integration import read, install
    from .main import version
    from . import presentation as ui
    minimum = '0.38.0-beta' if sys.platform == 'win32' else '0.32.0-beta'
    if dist.version_key(version(source_root)) < dist.version_key(minimum) and read(args.data_dir) is None:
        return
    with ui.Progress('Preparing official Codex integration', compact=True):
        result = install(args.data_dir, source_root)
        ui.report(result, title='Codex integration')
    if result.get('mode') == 'native':
        print('Native mode selected. Use harnex init in a terminal or codex update --auto to recheck the adapter.')
        return
    print('Ready: launch codex in any project and enter /harnex/ to choose Init or another management action.')


def _pause_installer(paused: bool) -> None:
    """Pause the installer's timer while its child asks on the real terminal."""
    name = os.environ.get('HARNESS_INSTALL_PAUSE_FILE')
    if not name:
        return
    path = Path(name)
    if not path.name.startswith('harness-codex-progress-') or path.is_symlink():
        return
    try:
        with path.open('r+', encoding='utf-8', newline='\n') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return
            if stream.read(128) not in {'Harness installation progress\nrunning\n', 'Harness installation progress\npaused\n'}:
                return
            stream.seek(0)
            stream.write('Harness installation progress\n' + ('paused\n' if paused else 'running\n'))
            stream.truncate()
    except OSError:
        pass


def choose(data_root: Path, bin_dir: Path, selection: str) -> tuple[str, dict | None]:
    root, binary = dist._storage_path(data_root), dist._storage_path(bin_dir)
    if os.path.lexists(root / '.command-migration.json'):
        dist.migrate_command(root)
    if os.path.lexists(root / '.entrypoint-migration.json'):
        from .installation_paths import repair_entrypoints
        repair_entrypoints(root)
    existing = dist.installed_status(root) if root.exists() and any(root.iterdir()) else None
    if existing is None:
        commands = [binary / name for name in ('harnex', 'harnex.cmd', 'harness-codex', 'harness-codex.cmd') if os.path.lexists(binary / name)]
        if commands:
            raise ValueError('HarnEX commands exist without a verified installation; inspect these preserved files before reinstalling: ' + ', '.join(map(str, commands)))
        # Shared PATH registration is not an installation or saved preferences.
        return 'fresh' if selection == 'ask' else selection, None
    if selection != 'ask':
        return selection, existing
    message = ('\nAn existing HarnEX installation was found.\n'
               '  reuse  Keep its update preferences and verified installation.\n'
               '  reset  Reset HarnEX update preferences, check cache and managed PATH registration.\n'
               '         Project harnesses and unrelated shell settings are preserved.\n'
               'Choose reuse/reset [reuse]; Ctrl+C cancels: ')
    try:
        _pause_installer(True)
        if sys.stdin.isatty() and sys.stdout.isatty():
            while True:
                answer = input(message).strip().casefold() or 'reuse'
                if answer in {'reuse', 'reset'}:
                    break
        else:
            # A curl | sh bootstrap reads its program from a pipe. Ask through
            # the controlling terminal; never interpret piped script bytes as approval.
            with open('CONIN$' if os.name == 'nt' else '/dev/tty', 'r') as reader, \
                 open('CONOUT$' if os.name == 'nt' else '/dev/tty', 'w') as writer:
                if not reader.isatty() or not writer.isatty():
                    raise OSError('No controlling terminal')
                while True:
                    writer.write(message)
                    writer.flush()
                    answer = reader.readline()
                    if not answer:
                        raise EOFError('Terminal input closed')
                    answer = answer.strip().casefold() or 'reuse'
                    if answer in {'reuse', 'reset'}:
                        break
    except (OSError, EOFError) as exc:
        raise ValueError('Existing installation needs a choice. Run in a terminal, or specify --existing reuse/reset.') from exc
    finally:
        _pause_installer(False)
    return answer, existing


def reset_check_cache(root: Path) -> None:
    root = dist._storage_path(root)
    with dist._lock(root):
        dist.installed_status(root)
        cache = dist._storage_path(root / 'last-check.json')
        if cache.exists():
            dist.check_due(root)
            cache.unlink()


def path_registration(bin_dir: Path, *, reset=False, dry_run=False, previous=None) -> dict:
    if os.name == 'nt':
        from .windows_path import register_path, unregister_path
        if reset:
            unregister_path(bin_dir, dry_run=dry_run)
        return register_path(bin_dir, dry_run=dry_run)
    from .shell import register_path, reset_path
    return reset_path(bin_dir, dry_run=dry_run, previous=previous) if reset else register_path(bin_dir, dry_run=dry_run, previous=previous)
