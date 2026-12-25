"""User-requested /harnex/ controls over the native protocol, without inference for queries.

The qualified namespace passes the native path-input parser. It is not a new
built-in slash menu and does not intercept terminal keys or relax permissions.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import shlex
import signal
import sys
import uuid

from . import presentation as ui
from .paths import project_root, project_target

COMMANDS = ('status', 'settings', 'init', 'config', 'maintenance', 'doctor', 'routing', 'jev', 'graft', 'switch', 'update', 'remove', 'reset', 'tool', 'help')
LOCAL_OPTIONS = {
    'status': (), 'doctor': (),
    'settings': ('--maintenance', '--adaptive'),
    'maintenance': ('--mode', '--schedule', '--max-reviews-per-day', '--min-interval-seconds', '--max-interval-seconds',
                    '--max-review-seconds', '--reported-token-budget', '--change', '--observation', '--revision', '--outcome',
                    '--source', '--model', '--effort', '--category', '--decision', '--plan', '--yes', '--session-ref',
                    '--reason', '--evidence', '--lease', '--reported-tokens'),
    'routing': ('--prompt-file', '--catalog', '--profiles', '--previous-tier', '--previous-model', '--previous-effort',
                '--continue-task', '--failures', '--model', '--effort', '--adaptive', '--adaptive-policy', '--feedback',
                '--outcome', '--source', '--cause', '--yes'),
    'jev': ('--mode', '--model', '--daily-calls', '--query-id', '--relevant', '--yes'),
    'graft': ('--timeout', '--adopt-skill', '--limit', '--max-chars', '--name'),
}
REVIEW_PROMPT = (
    'Review this project\'s eligible HarnEX maintenance concerns using its installed maintenance workflow. '
    'Read current status first. Respect existing off/suggest/auto mode, review leases, budgets, active sessions and existing-skill scope. '
    'Do not manufacture a concern or bypass a limit. If no review is eligible, report that without regenerating the harness. '
    'Use the current conversation permissions and record the actual outcome; do not claim measured savings without evidence.')


def manifest_stamp(root):
    try:
        info = (root / '.harness/manifest.json').stat()
        return info.st_mtime_ns, info.st_ctime_ns, info.st_size
    except OSError:
        return None


@dataclass(frozen=True)
class Configuration:
    """Keep the approved project and native turn together until validation."""
    thread: str
    root: Path
    command: str
    previous: tuple | None
    target: tuple
    turn: str | None = None


def target_identity(root):
    """Bind a canonical project or its closest existing parent until normal exit."""
    if project_target(root) != root:
        raise ValueError('Project location changed. Select it again before continuing.')
    for path in (root, *root.parents):
        if path.is_dir():
            info = path.stat()
            return str(path), info.st_dev, info.st_ino
    raise ValueError('Cannot identify the selected project directory.')


def check_target(root, expected):
    """Refuse redirected, newly occupied or replaced project locations."""
    if target_identity(root) != expected:
        raise ValueError('Project location changed. Select it again before continuing.')


def parse(params):
    """Recognize reserved commands locally, including unsupported multipart input."""
    items = params.get('input')
    if not isinstance(items, list):
        return None
    namespaces = ('/harnex/', '/harness/')
    # A client may split one command over adjacent text items. Inspect only the
    # start of the combined text, plus individual commands next to attachments.
    prefix, limit = '', max(map(len, namespaces))
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('text'), str):
            continue
        text = item['text'].lstrip()
        if len(prefix) < limit:
            prefix += text[:limit - len(prefix)]
        if text.startswith(namespaces) or prefix.startswith(namespaces):
            break
    else:
        return None
    if len(items) != 1 or items[0].get('type') != 'text' or not items[0]['text'].startswith(namespaces):
        raise ValueError('Send one /harnex/ command without other text, attachments or skills. No model request was sent.')
    text = items[0]['text']
    if len(text) > 8192 or '\n' in text or '\r' in text:
        raise ValueError('Use one bounded /harnex/ command; quote ordinary discussion of this namespace.')
    namespace = '/harnex/' if text.startswith('/harnex/') else '/harness/'
    lexer = shlex.shlex(text[len(namespace):], posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    if os.name == 'nt':
        # Windows separators, including UNC prefixes and trailing separators, are literal.
        # POSIX quote concatenation still decodes the relay's shlex.join reservations.
        lexer.escape = ''
    arguments = list(lexer)
    command = arguments.pop(0) if arguments else 'help'
    if command not in COMMANDS:
        raise ValueError('Unknown HarnEX command. Use /harnex/help.')
    return command, arguments


class Controls:
    def __init__(self, relay, send, call, submit=None):
        self.relay, self.send, self.call = relay, send, call
        self.submit = submit
        self.source = Path(__file__).resolve().parents[1]
        self.tasks, self.answers, self.busy, self.configuring = {}, {}, set(), {}
        self.completions, self.completion_turns, self.pending_configurations = {}, {}, {}
        self.prefix = 'harness-control-' + uuid.uuid4().hex + '-'

    async def event(self, method, **params):
        await self.send({'method': method, 'params': params})

    async def cwd(self, thread):
        result = await self.call('thread/read', {'threadId': thread, 'includeTurns': False})
        metadata = result.get('thread') if isinstance(result, dict) else None
        cwd = metadata.get('cwd') if isinstance(metadata, dict) else None
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            raise ValueError('Codex did not report the conversation directory; no project was selected.')
        return project_root(cwd)

    async def root(self, params):
        from .workspace_context import nearest_project
        location = await self.cwd(params['threadId'])
        return nearest_project(location)

    async def cli(self, root, arguments, *, timeout=60, global_command=False, output_limit=96 * 1024):
        env = {**self.relay.env, 'HARNESS_NO_UPDATE_CHECK': '1', 'PYTHONIOENCODING': 'utf-8'}
        job = None
        if os.name == 'nt':
            from .windows_job import spawn
        else:
            spawn = asyncio.create_subprocess_exec
        command = list(arguments)
        if not global_command:
            # Maintenance owns the project option above its action subparsers.
            index = 1 if command[0] == 'maintenance' else len(command)
            command[index:index] = ['--project', str(root)]
        starting = asyncio.create_task(spawn(sys.executable, '-B', str(self.source / 'harness.py'),
            '--no-update-check', *command, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env, cwd=root, start_new_session=True))
        interrupted = False
        while True:
            try:
                started = await asyncio.shield(starting)
                if os.name == 'nt':
                    process, job = started
                else:
                    process = started
                break
            except asyncio.CancelledError:
                if starting.cancelled():
                    raise
                interrupted = True
        chunks, length, truncated = [], 0, False
        async def output():
            nonlocal length, truncated
            while block := await process.stdout.read(4096):
                if len(block) > output_limit - length:
                    truncated = True
                if length < output_limit:
                    chunks.append(block[:output_limit - length])
                    length += len(chunks[-1])
            await process.wait()
        async def stop():
            if job is not None:
                job.close()
                await asyncio.wait_for(process.wait(), 5)
            else:
                try:
                    # Let Python helpers unwind and reap separately grouped
                    # npm, sandbox probes and native metadata subprocesses.
                    os.killpg(process.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(output(), 15)
                except asyncio.TimeoutError:
                    pass
                finally:
                    # A completed leader does not establish that its children
                    # stopped; some helpers also close their inherited output.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    await asyncio.wait_for(process.wait(), 5)
        try:
            if interrupted:
                raise asyncio.CancelledError
            await asyncio.wait_for(output(), timeout)
        finally:
            cleanup = asyncio.create_task(stop())
            while True:
                try:
                    await asyncio.shield(cleanup)
                    break
                except asyncio.CancelledError:
                    if cleanup.cancelled():
                        raise
                    interrupted = True
            if interrupted:
                raise asyncio.CancelledError
        text = ui.clean(b''.join(chunks).decode('utf-8', errors='replace').replace('\r\n', '\n'))
        if truncated:
            raise ValueError('Management output exceeded its display limit. Inspect the project with the terminal CLI before continuing.')
        if process.returncode:
            raise ValueError(text[-12000:] or 'HarnEX command did not complete')
        return text

    async def ask(self, thread, turn, question, options=None):
        identity = self.prefix + uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.answers[identity] = future
        try:
            await self.send({'id': identity, 'method': 'item/tool/requestUserInput', 'params': {
                'threadId': thread, 'turnId': turn, 'itemId': identity, 'isBlocking': True,
                'questions': [{'id': 'choice', 'header': 'HarnEX', 'question': question, 'isOther': False, 'isSecret': False,
                               'options': [{'label': label, 'description': description} for label, description in options] if options is not None else None}]}})
            value = await future
            answers = (value.get('result', {}).get('answers', {}).get('choice') or {}).get('answers', [])
            if options is None and len(answers) == 1 and isinstance(answers[0], str):
                # Native free-text questions serialize their note with this prefix.
                answers = [answers[0].removeprefix('user_note: ')]
            if (len(answers) != 1 or not isinstance(answers[0], str) or not answers[0].strip()
                    or len(answers[0]) > 4000 or any(ord(c) < 32 and c not in '\n\t' for c in answers[0])
                    or options is not None and answers[0] not in [label for label, _ in options]):
                raise ValueError('No valid HarnEX input was confirmed; nothing further was applied.')
            return answers[0]
        finally:
            self.answers.pop(identity, None)

    async def choose(self, thread, turn, question, options):
        return await self.ask(thread, turn, question, options)

    async def enter(self, thread, turn, question):
        while True:
            value = (await self.ask(thread, turn, question)).strip()
            if '\n' not in value and '\r' not in value and '\t' not in value:
                return value
            await self.text(thread, turn, 'Use one line for this input. Choose a Markdown brief for longer project descriptions.')

    def queued_action(self, action=None):
        action = self.relay.after_exit if action is None else action
        if not action:
            return 'After exit: no action queued.'
        kind = action.get('action')
        label = {'switch': 'Open project conversation', 'configure': 'Configure project',
                 'update': 'Update HarnEX', 'uninstall': 'Uninstall HarnEX', 'jev': 'Private Jev ' + action.get('operation', '')}.get(kind, 'Unknown action')
        if action.get('root'):
            label += ': ' + ui.clean(action['root'])
        if kind == 'switch':
            label += ' (resume picker)' if action.get('resume') else ' (new conversation)'
        return 'After exit: ' + label + '. Use /quit when ready.'

    async def queue(self, thread, turn, action, *, target=None):
        current = self.relay.after_exit
        if current and current != action:
            choice = await self.choose(thread, turn, self.queued_action(current) + '\nRequested: ' + self.queued_action(action),
                [('Keep queued action', 'Preserve the existing reservation'), ('Replace queued action', 'Replace it with the displayed request')])
            if choice != 'Replace queued action':
                return False
        if 'root' in action:
            check_target(Path(action['root']), target)
        self.relay.after_exit_target = target
        self.relay.after_exit = action
        return True

    def cancel_queued(self, kind):
        current = self.relay.after_exit
        if not current or current.get('action') != kind:
            return 'No ' + kind + ' action was cancelled.\n' + self.queued_action()
        self.relay.after_exit = None
        self.relay.after_exit_target = None
        return 'Queued ' + kind + ' action cancelled.\n' + self.queued_action()

    async def configuration(self, params, root, command, arguments, *, target=None):
        from .management_wizard import goal_arguments
        from .project import _configuration_prompt, load_installer, _assert_no_transaction, _check_missing_manifest
        thread = params['threadId']
        if root != await self.cwd(thread):
            raise ValueError('Use the Init or Config menu to confirm another project and open its own conversation after /quit.')
        if target is None:
            target = target_identity(root)
        else:
            check_target(root, target)
        goal, _ = goal_arguments(root, arguments)
        _assert_no_transaction(root, load_installer(self.source))
        _check_missing_manifest(root)
        self.configuring.pop(thread, None)
        await self.cancel_completion(thread)
        check_target(root, target)
        await self.cli(root, ['init', '--install-only'], timeout=90)
        await self.call('skills/list', {'cwds': [str(root)], 'forceReload': True})
        check_target(root, target)
        setup = Configuration(thread, root, command, manifest_stamp(root), target)
        return {**params, 'cwd': str(root), 'input': [{'type': 'text', 'text': _configuration_prompt(goal)}]}, setup

    def accept_configuration(self, response):
        """Activate only an acknowledged native request, before processing its turn events."""
        setup = self.pending_configurations.pop(response.get('id'), None)
        if setup is None or 'error' in response:
            return
        result = response.get('result')
        turn = result.get('turn') if isinstance(result, dict) else None
        if (isinstance(turn, dict) and isinstance(turn.get('id'), str) and turn['id']
                and result.get('threadId', setup.thread) == setup.thread and turn.get('status') not in {'failed', 'interrupted'}):
            self.configuring[setup.thread] = replace(setup, turn=turn['id'])

    def followup(self, identity, params):
        """Continue a clarification only if the approved project is still unchanged."""
        from .model_routing import starts_new_task
        thread = params.get('threadId')
        setup = self.configuring.get(thread)
        if not setup or setup.turn is not None:
            return
        self.configuring.pop(thread)
        text = '\n'.join(item['text'] for item in params.get('input', [])
                         if isinstance(item, dict) and isinstance(item.get('text'), str))
        if not text.strip() or starts_new_task(text) or identity is None:
            return
        try:
            check_target(setup.root, setup.target)
            if params.get('cwd') and project_root(params['cwd']) != setup.root:
                return
        except (OSError, ValueError):
            return
        if manifest_stamp(setup.root) == setup.previous:
            self.pending_configurations[identity] = setup

    async def text(self, thread, turn, text):
        item = {'id': self.prefix + uuid.uuid4().hex, 'type': 'agentMessage', 'text': text, 'phase': 'final', 'memoryCitation': None}
        await self.event('item/started', threadId=thread, turnId=turn, item={**item, 'text': ''})
        await self.event('item/agentMessage/delta', threadId=thread, turnId=turn, itemId=item['id'], delta=text)
        await self.event('item/completed', threadId=thread, turnId=turn, item=item)

    async def intercept(self, message):
        identity, method = message.get('id'), message.get('method')
        if method is None and isinstance(identity, str) and identity.startswith(self.prefix):
            future = self.answers.get(identity)
            if future is not None and not future.done():
                future.set_result(message)
            return True
        params = message.get('params') or {}
        if method == 'turn/interrupt' and params.get('turnId') in self.completion_turns:
            thread = self.completion_turns[params['turnId']]
            await self.cancel_completion(thread)
            await self.send({'id': identity, 'result': {}})
            return True
        if method == 'turn/interrupt' and params.get('turnId') in self.tasks:
            self.tasks[params['turnId']].cancel()
            await self.send({'id': identity, 'result': {}})
            return True
        if method == 'turn/interrupt':
            setup = self.configuring.get(params.get('threadId'))
            if setup and setup.turn and setup.turn == params.get('turnId'):
                self.configuring.pop(setup.thread)
        if method not in {'turn/start', 'turn/steer'}:
            return False
        parsed = parse(params)
        if parsed is None:
            if self.tasks:
                raise ValueError('Finish or cancel the HarnEX menu before submitting another task.')
            if method == 'turn/start':
                self.followup(identity, params)
            return False
        if method == 'turn/steer' or self.busy or self.tasks or self.pending_configurations:
            raise ValueError('Wait for the current task to finish before running HarnEX management.')
        command, arguments = parsed
        root = await self.root(params)
        if command in {'init', 'config'} and arguments:
            cwd = await self.cwd(params['threadId'])
            if arguments[0] == '--project' and len(arguments) >= 2:
                root, arguments = project_root(cwd / Path(arguments[1]).expanduser()), arguments[2:]
            if root != cwd:
                raise ValueError('Use the Init or Config menu to select another project with its own conversation and permissions.')
            if arguments and (arguments[0] not in {'--goal', '--goal-file'} or len(arguments) != 2):
                raise ValueError('Use /harnex/' + command + ' [--goal "DESCRIPTION" | --goal-file "PATH"].')
            if command == 'init' and (root / '.harness/manifest.json').exists():
                command, arguments = 'status', []
            else:
                if identity is None:
                    raise ValueError('Project configuration needs a native request ID.')
                message['params'], self.pending_configurations[identity] = await self.configuration(params, root, command, arguments)
                return False
        if command == 'maintenance' and arguments == ['review']:
            message['params'] = {**params, 'input': [{'type': 'text', 'text': REVIEW_PROMPT}]}
            return False
        turn = str(uuid.uuid4())
        task = asyncio.create_task(self.handle(identity, params['threadId'], turn, root, command, arguments, params))
        self.tasks[turn] = task
        task.add_done_callback(lambda done: self.tasks.pop(turn, None))
        return True

    async def handle(self, identity, thread, turn, root, command, arguments, params=None):
        value = {'id': turn, 'items': [], 'status': 'inProgress', 'error': None}
        await self.send({'id': identity, 'result': {'turn': value}})
        await self.event('turn/started', threadId=thread, turn=value)
        status = 'completed'
        submission = None
        setup = None
        try:
            text = await self.execute(thread, turn, root, command, arguments)
            if isinstance(text, dict) and 'configuration' in text:
                if self.submit is None:
                    raise ValueError('Native configuration submission is unavailable; no model task was started.')
                submission, setup = await self.configuration(params, *text['configuration'], target=text.get('target'))
                text = 'Settings confirmed. Starting project configuration with this conversation model and permissions.'
            elif isinstance(text, dict) and 'review' in text:
                if self.submit is None:
                    raise ValueError('Native review submission is unavailable; no model task was started.')
                submission = {**params, 'input': [{'type': 'text', 'text': REVIEW_PROMPT}]}
                text = 'Starting the requested maintenance review with the current model and permissions.'
            await self.text(thread, turn, 'HarnEX management · local command\n\n```text\n' + text.replace('```', "'''") + '\n```')
        except asyncio.CancelledError:
            status = 'interrupted'
        except Exception as exc:
            status = 'failed'
            value['error'] = {'message': ui.clean(exc), 'codexErrorInfo': None, 'additionalDetails': None}
            await self.text(thread, turn, 'HarnEX management: ' + ui.clean(exc))
        finally:
            await self.event('turn/completed', threadId=thread, turn={**value, 'status': status})
        if submission is not None and status == 'completed':
            try:
                if self.submit is None:
                    raise ValueError('Native configuration submission is unavailable; no model task was started.')
                await self.submit(submission, setup=setup)
            except (OSError, ValueError, TimeoutError) as exc:
                await self.event('warning', threadId=thread, message='Configuration submission was not confirmed. Check the conversation before retrying; no automatic replay. ' + ui.clean(exc))

    async def execute(self, thread, turn, root, command, arguments, *, from_menu=False):
        if command == 'help':
            if arguments:
                raise ValueError('Use /harnex/help without arguments.')
            from .management_wizard import menu
            return await menu(self, thread, turn, root)
        if command == 'settings' and not arguments:
            from .management_wizard import settings
            result = await settings(self, thread, turn, root)
            return result if result is not None or from_menu else 'No settings changed.'
        if command in {'remove', 'reset'}:
            if arguments not in ([], ['--include-generator']) or command == 'reset' and arguments:
                raise ValueError('Removal accepts only --include-generator; reset accepts no arguments.')
            plan = json.loads(await self.cli(root, ['remove', *arguments, '--dry-run', '--json'], output_limit=4 * 1024 * 1024))
            if command == 'reset' and plan.get('resetConflict'):
                raise ValueError(plan['resetConflict'])
            if not plan.get('actions'):
                return 'No owned files to remove. Use /harnex/init to configure the project.'
            preview = '\n'.join(item['action'] + ': ' + item['path'] for item in plan['actions'])
            await self.text(thread, turn, '```text\n' + preview.replace('```', "'''") + '\n```')
            choice = await self.choose(thread, turn, 'Project: ' + ui.clean(root) + '\nRemove only the displayed owned project files?', [('Remove', 'Apply the reviewed removal'), ('Back', 'Preserve all files')])
            if choice == 'Back':
                return None if from_menu else 'Removal cancelled; no files changed.'
            self.configuring.pop(thread, None)
            await self.cancel_completion(thread)
            result = await self.cli(root, ['remove', *arguments, '--yes', '--json', '--expected-plan', plan['planDigest']], output_limit=4 * 1024 * 1024)
            report = json.loads(result)
            from .project_cleanup import candidates, remove_empty
            selected = candidates(root, report)
            if report.get('state') != 'removed' or report.get('recoveryRequired'):
                return 'Removal needs attention. Use /harnex/doctor before continuing.\n' + result
            if selected:
                choice = await self.choose(thread, turn, 'Owned files removed. Also remove empty component folders? User files and global Codex settings remain protected.',
                    [('Remove empty folders', 'Only empty parents of removed files'), ('Keep folders', 'Leave remaining directories in place')])
                if choice == 'Remove empty folders':
                    cleanup = await asyncio.to_thread(remove_empty, root, selected)
                    result = 'Empty folders removed: ' + str(len(cleanup['removed'])) + '; retained: ' + str(len(cleanup['retained']))
                else:
                    result = 'Remaining directories retained.'
            else:
                result = 'No empty component parents remain.'
            if command == 'reset':
                return 'Owned files removed. ' + result + '\nRun /harnex/init to review the new design with the current model and permissions. No replacement was generated yet.'
            return 'Owned files removed. ' + result + '\nExisting conversation context may still contain old instructions; use a fresh conversation before further project work.'
        if command == 'switch':
            return await self.switch(thread, turn, root, arguments, from_menu=from_menu)
        if command == 'update':
            if arguments == ['--cancel']:
                return self.cancel_queued('update')
            if arguments not in ([], ['--check']):
                raise ValueError('Use /harnex/update or /harnex/update --check.')
            value = json.loads(await self.cli(root, ['update', '--check', '--json'], timeout=45, global_command=True))
            import io
            from contextlib import redirect_stdout
            with redirect_stdout(io.StringIO()) as output:
                ui.update_report(value)
            report = output.getvalue()
            if arguments or not value.get('updateAvailable'):
                return report + '\n' + self.queued_action()
            await self.text(thread, turn, report)
            choice = await self.choose(thread, turn, 'Install a HarnEX update after leaving this Codex screen?',
                [('Later', 'Keep this installation and conversation running'), ('Update after exit', 'Run the updater when you exit Codex normally')])
            if choice == 'Update after exit':
                if not await self.queue(thread, turn, {'action': 'update'}):
                    return 'Existing reservation retained.\n' + self.queued_action()
                return 'Update queued. Finish active work, then use /quit. HarnEX will update outside the conversation; launch codex again afterwards.'
            return 'No new update was queued.\n' + self.queued_action()
        if command in {'init', 'config'}:
            from .management_wizard import configure
            result = await configure(self, thread, turn, root, command)
            return result if result is not None or from_menu else 'Returned without configuring a project.'
        if command == 'tool' and not arguments:
            from .management_wizard import tools
            result = await tools(self, thread, turn, root, command)
            return result if result is not None or from_menu else 'No tool changes.'
        if command not in LOCAL_OPTIONS:
            raise ValueError('Unsupported local command')
        if command == 'jev' and any(word in {'login', 'logout', '--replace-key'} for word in arguments):
            return 'Run harnex jev login/logout in your terminal. Never paste API keys into a Codex conversation.'
        options = LOCAL_OPTIONS[command]
        if command == 'maintenance' and arguments[:1] == ['observe']:
            options += ('--runtime',)
        if any(word.startswith('-') and word.partition('=')[0] not in options for word in arguments):
            raise ValueError('Use the terminal CLI for this option. Project and runtime come from the current conversation.')
        if command == 'routing' and not arguments:
            arguments = ['--adaptive', 'status']
        if command == 'graft' and not arguments:
            arguments = ['status']
        result = await self.cli(root, [command, *arguments], timeout=180 if command == 'graft' else 60)
        return result + '\n' + self.queued_action() if command == 'status' else result

    async def switch(self, thread, turn, root, arguments, *, from_menu=False):
        if arguments == ['--cancel']:
            return self.cancel_queued('switch')
        from .management_wizard import switch
        result = await switch(self, thread, turn, root, arguments)
        return result if result is not None or from_menu else 'Project unchanged.'

    async def observe(self, message):
        method, params = message.get('method'), message.get('params') or {}
        thread = params.get('threadId')
        if method == 'turn/started':
            self.busy.add(thread)
        elif method == 'turn/completed':
            setup = self.configuring.get(thread)
            native = params.get('turn') or {}
            if setup and setup.turn and native.get('id') == setup.turn:
                self.configuring.pop(thread)
                if native.get('status') == 'completed':
                    current = manifest_stamp(setup.root)
                    if current == setup.previous:
                        self.configuring[thread] = replace(setup, turn=None)
                    elif current is not None and thread not in self.completions:
                        task = asyncio.create_task(self.finish_configuration(setup, current))
                        self.completions[thread] = task
                        self.completion_turns[setup.turn] = thread
            self.busy.discard(thread)

    async def finish_configuration(self, setup, stamp):
        """Recheck the project immediately before invoking the completion helper."""
        thread, turn = setup.thread, setup.turn
        try:
            check_target(setup.root, setup.target)
            if manifest_stamp(setup.root) != stamp:
                raise ValueError('The project manifest changed before validation. Run config again.')
            await self.complete_init(thread, turn, setup.root, setup.command)
        except (OSError, ValueError) as exc:
            await self.text(thread, turn, 'HarnEX configuration not confirmed: ' + ui.clean(exc))
        finally:
            self.completions.pop(thread, None)
            self.completion_turns.pop(turn, None)

    async def cancel_completion(self, thread):
        task = self.completions.get(thread)
        if task is not None:
            self.configuring.pop(thread, None)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.completions.pop(thread, None)
            for turn, owner in list(self.completion_turns.items()):
                if owner == thread:
                    self.completion_turns.pop(turn, None)

    async def complete_init(self, thread, turn, root, command):
        try:
            arguments = ['_complete-init' if command == 'init' else '_complete-config', '--codex-binary', self.relay.binary]
            result = await self.cli(root, arguments, timeout=240)
            observer = getattr(getattr(self.relay, 'policy', None), 'observer', None)
            if observer is not None:
                observer.managers.clear()
            await self.text(thread, turn, 'HarnEX configuration validation\n\n```text\n' + result.replace('```', "'''") + '\n```\nUse /harnex/settings for preferences. Native agent loading still requires confirmation.')
            return True
        except (OSError, ValueError, TimeoutError) as exc:
            await self.text(thread, turn, 'HarnEX configuration not confirmed: ' + ui.clean(exc))
            return False

    async def close(self):
        tasks = [*self.tasks.values(), *self.completions.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.pending_configurations.clear()
        self.configuring.clear()
        self.completions.clear()
        self.completion_turns.clear()
        for future in self.answers.values():
            if not future.done():
                future.cancel()
