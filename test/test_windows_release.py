"""One-off Windows publication must preserve Linux assets and source identity."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import zipfile

from build.artifacts import write_artifacts
from build import windows_release as release
from test_native_ui import fixture, archive, VERSION

ROOT = Path(__file__).resolve().parents[1]


class WindowsReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.dist, self.published = self.root / 'dist', self.root / 'published'
        self.published.mkdir()
        self.commit = 'b' * 40
        bootstraps = {name: (ROOT / 'installer' / name).read_bytes() for name in ('install_harnex.sh', 'install_harnex.ps1')}
        self.incoming = write_artifacts(self.dist, VERSION, self.commit, {'harness.py': b'fixture'}, bootstraps, platform='both')
        self.original = {key: value for key, value in self.incoming.items() if not key.startswith('windows')}
        self.linux_native = f'harness-codex-ui-{VERSION}-linux-x86_64.tar.gz'
        self.original.update(platforms=['linux'], nativeUi={self.linux_native: {'sha256': 'c' * 64, 'size': 123}})
        self.save_original()
        sums = release.checksums(self.dist / 'SHA256SUMS')
        self.old_sums = {key: value for key, value in sums.items() if key.endswith(('-linux.tar.gz', '.sh'))}
        self.old_sums[self.linux_native] = 'c' * 64
        self.save_sums()
        self.native = f'harness-codex-ui-{VERSION}-windows-x86_64.tar.gz'
        native_root = self.root / 'native'
        fixture(native_root)
        metadata = json.loads((native_root / 'harness-ui.json').read_text())
        metadata['harnessSourceCommit'] = self.commit
        (native_root / 'harness-ui.json').write_text(json.dumps(metadata))
        archive(native_root, self.dist / self.native)

    def save_original(self):
        (self.published / 'build.json').write_text(json.dumps(self.original))

    def save_sums(self):
        (self.published / 'SHA256SUMS').write_text(''.join(f'{value}  {name}\n' for name, value in self.old_sums.items()))

    def test_supplement_keeps_linux_metadata_and_repeat_is_idempotent(self):
        merged, sums, additions = release.prepare(self.dist, self.published, self.commit)
        for name, value in self.old_sums.items():
            self.assertEqual(sums[name], value)
        for key in ('commit', 'sha256', 'bootstrapSha256', 'artifact'):
            self.assertEqual(merged[key], self.original[key])
        self.assertEqual(merged['nativeUi'][self.linux_native], self.original['nativeUi'][self.linux_native])
        self.assertEqual(len(additions), 3)
        self.original, self.old_sums = merged, sums
        self.save_original()
        self.save_sums()
        self.assertEqual(release.prepare(self.dist, self.published, self.commit), (merged, sums, additions))

    def test_other_source_or_unpublished_native_release_is_rejected(self):
        for updates in ({'commit': 'd' * 40}, {'developmentBuild': True}, {'nativeUi': {}}, {'version': '0.1.0-beta'}):
            with self.subTest(updates=updates):
                saved = self.original.copy()
                self.original.update(updates)
                self.save_original()
                with self.assertRaises(ValueError):
                    release.prepare(self.dist, self.published, self.commit)
                self.original = saved
        self.save_original()

    def test_official_relay_linux_release_accepts_windows_without_a_linux_native_asset(self):
        self.original.pop('nativeUi')
        self.old_sums.pop(self.linux_native)
        self.save_original()
        self.save_sums()
        original = self.original.copy()
        merged, sums, additions = release.prepare(self.dist, self.published, self.commit)
        self.assertEqual(set(merged['nativeUi']), {self.native})
        self.assertNotIn(self.linux_native, sums)
        for name in ('commit', 'sha256', 'bootstrapSha256', 'artifact'):
            self.assertEqual(merged[name], original[name])
        self.original, self.old_sums = merged, sums
        self.save_original()
        self.save_sums()
        self.assertEqual(release.prepare(self.dist, self.published, self.commit), (merged, sums, additions))

    def test_official_windows_supplement_publishes_only_zip_and_installer(self):
        """Require the same Linux source and allow idempotent publication without a patched UI."""
        version = '0.38.0-beta'
        dist = self.root / 'official'
        bootstraps = {name: (ROOT / 'installer' / name).read_bytes() for name in ('install_harnex.sh', 'install_harnex.ps1')}
        incoming = write_artifacts(dist, version, self.commit, {'harness.py': b'fixture'}, bootstraps, platform='both')
        self.original = {key: value for key, value in incoming.items() if not key.startswith('windows')}
        self.original['platforms'] = ['linux']
        self.old_sums = {key: value for key, value in release.checksums(dist / 'SHA256SUMS').items() if key.endswith(('-linux.tar.gz', '.sh'))}
        self.save_original()
        self.save_sums()
        merged, sums, additions = release.prepare(dist, self.published, self.commit)
        self.assertEqual(set(additions), {'install_harnex.ps1', 'harness-codex-0.38.0-beta-windows.zip'})
        self.assertNotIn('nativeUi', merged)
        self.assertEqual(merged['platforms'], ['linux', 'windows'])
        self.assertEqual(len(sums), 4)
        self.original, self.old_sums = merged, sums
        self.save_original()
        self.save_sums()
        self.assertEqual(release.prepare(dist, self.published, self.commit), (merged, sums, additions))
        notes = release.notes('Linux instructions.', version)
        self.assertIn('official Windows Codex CLI', notes)
        self.assertIn('-Existing reuse', notes)
        self.assertNotIn('harness-codex-ui-', notes)

    def test_interrupted_metadata_upload_keeps_windows_undiscoverable_until_retry(self):
        """Expose the Windows installer only after the checksums are published."""
        version = '0.38.0-beta'
        bootstrap = 'install_harnex.ps1'
        bootstraps = {name: (ROOT / 'installer' / name).read_bytes() for name in ('install_harnex.sh', bootstrap)}
        dist = self.root / 'official'
        write_artifacts(dist, version, self.commit, {'harness.py': b'fixture'}, bootstraps, platform='both')
        remote = self.root / 'linux'
        write_artifacts(remote, version, self.commit, {'harness.py': b'fixture'}, bootstraps, platform='linux')
        uploads = []

        def gh(arguments, **kwargs):
            """Simulate a failed checksum upload followed by an idempotent retry."""
            if arguments[1:3] == ['release', 'view']:
                return json.dumps({'isDraft': False, 'assets': [{'name': p.name} for p in remote.iterdir()], 'body': ''})
            if arguments[1] == 'api':
                return json.dumps({'object': {'type': 'commit', 'sha': self.commit}})
            if arguments[2] == 'download':
                target = Path(arguments[arguments.index('--dir') + 1])
                for i, arg in enumerate(arguments):
                    if arg == '--pattern':
                        shutil.copyfile(remote / arguments[i + 1], target / arguments[i + 1])
            elif arguments[2] == 'upload':
                asset = Path(arguments[4])
                if asset.name == 'SHA256SUMS' and interrupt:
                    raise OSError('interrupted upload')
                shutil.copyfile(asset, remote / asset.name)
                uploads.append(asset.name)
            return ''

        interrupt = True
        with mock.patch.object(release.subprocess, 'check_output', side_effect=gh):
            with self.assertRaisesRegex(OSError, 'interrupted upload'):
                release.publish(dist, self.commit, 'sholee-pt/HarnEX')
            self.assertFalse((remote / bootstrap).exists())
            interrupt = False
            release.publish(dist, self.commit, 'sholee-pt/HarnEX')
        self.assertEqual(uploads, [f'harness-codex-{version}-windows.zip', 'build.json', 'SHA256SUMS', bootstrap])

    def test_missing_published_linux_archive_cannot_start_a_windows_upload(self):
        """Remote Linux asset availability is checked before publishing the Windows supplement."""
        def gh(arguments, **kwargs):
            """Simulate valid metadata left behind after the Linux archive disappeared."""
            if arguments[1:3] == ['release', 'view']:
                return json.dumps({'isDraft': False, 'assets': [], 'body': ''})
            if arguments[1] == 'api':
                return json.dumps({'object': {'type': 'commit', 'sha': self.commit}})
            self.assertEqual(arguments[1:3], ['release', 'download'])
            target = Path(arguments[arguments.index('--dir') + 1])
            for path in self.published.iterdir():
                shutil.copyfile(path, target / path.name)
            shutil.copyfile(self.dist / 'install_harnex.sh', target / 'install_harnex.sh')
            return ''
        with mock.patch.object(release.subprocess, 'check_output', side_effect=gh):
            with self.assertRaisesRegex(ValueError, 'Published Linux asset'):
                release.publish(self.dist, self.commit, 'sholee-pt/HarnEX')

    def test_changed_existing_windows_binary_is_never_replaced(self):
        self.old_sums[self.native] = 'e' * 64
        self.save_sums()
        with self.assertRaisesRegex(ValueError, 'replacement refused'):
            release.prepare(self.dist, self.published, self.commit)

    def test_checksum_labels_cannot_hide_changed_zip_payload(self):
        name = f'harness-codex-{VERSION}-windows.zip'
        with zipfile.ZipFile(self.dist / name, 'w') as target:
            target.writestr(f'harness-codex-{VERSION}/harness.py', b'changed')
        self.incoming['windowsSha256'] = release.digest(self.dist / name)
        (self.dist / 'build.json').write_text(json.dumps(self.incoming))
        sums = release.checksums(self.dist / 'SHA256SUMS')
        sums[name] = self.incoming['windowsSha256']
        (self.dist / 'SHA256SUMS').write_text(''.join(f'{value}  {key}\n' for key, value in sums.items()))
        with self.assertRaisesRegex(ValueError, 'archive payload differs'):
            release.prepare(self.dist, self.published, self.commit)

    def test_mismatched_tag_cannot_start_remote_uploads(self):
        responses = [json.dumps({'isDraft': False, 'assets': [], 'body': ''}),
                     json.dumps({'object': {'type': 'commit', 'sha': 'f' * 40}})]
        with mock.patch.object(release.subprocess, 'check_output', side_effect=responses) as gh:
            with self.assertRaisesRegex(ValueError, 'Release tag'):
                release.publish(self.dist, self.commit, 'sholee-pt/HarnEX')
        self.assertEqual(gh.call_count, 2)
        self.assertIn('/git/ref/tags/v' + VERSION, gh.call_args_list[1].args[0][-1])
        self.assertFalse(any('upload' in call.args[0] for call in gh.call_args_list))

    def test_notes_are_additive_and_authorization_is_not_persistent(self):
        original = 'Linux instructions. Windows releases remain paused.'
        once = release.notes(original, VERSION)
        self.assertEqual(release.notes(once, VERSION), once)
        self.assertIn('Linux instructions.', once)
        self.assertIn('Future releases default to Linux', once)
        workflow = (ROOT / '.github/workflows/windows-release.yml').read_text()
        for trigger in ('push:', 'pull_request:', 'workflow_run:', 'schedule:', 'workflow_call:'):
            self.assertNotIn('\n  ' + trigger, workflow)
        self.assertIn('\n  workflow_dispatch:', workflow)
        self.assertIn('verify_windows_install.ps1', workflow)
        self.assertIn('windows-official-relay.json', workflow)
        self.assertNotIn('cargo build', workflow)
        self.assertNotIn('build/native_ui/', workflow)
        self.assertNotIn('windows-latest', (ROOT / '.github/workflows/codex-beta.yml').read_text())
