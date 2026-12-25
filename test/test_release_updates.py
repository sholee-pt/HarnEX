"""Platform-specific release selection and failure before tool activation."""
import copy
import hashlib
import io
import json
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

from harness_cli import auto_relay, codex_integration, distribution as dist, main, native_ui, official_codex, release_updates as updates
from test_cli_distribution import files, source
from test_native_ui import archive as native_archive, fixture as native_fixture
from test_windows_path import Registry


def release_fixture(version, platforms=('linux', 'windows')):
    names = ['SHA256SUMS', 'build.json']
    installer = 'install_harnex' if dist._version(version) >= dist._version('0.36.0-beta') else 'install_harness_codex'
    if 'linux' in platforms:
        names += [f'harness-codex-{version}-linux.tar.gz', installer + '.sh']
    if 'windows' in platforms:
        names += [f'harness-codex-{version}-windows.zip', installer + '.ps1']
        if dist._version(version) >= dist._version('0.39.0-beta'):
            names += ['SHA256SUMS-windows', 'build-windows.json']
        if dist._version(version) < dist._version('0.38.0-beta'):
            names.append(f'harness-codex-ui-{version}-windows-x86_64.tar.gz')
    return {'tag_name': 'v' + version, 'assets': [
        {'name': name, 'url': 'https://api.github.com/repos/sholee-pt/HarnEX/releases/assets/' + str(index + 1),
         'digest': 'sha256:' + 'a' * 64, 'size': 1, 'state': 'uploaded'} for index, name in enumerate(names)]}


class PlatformSelectionTests(unittest.TestCase):
    def test_new_platform_manifests_cannot_replace_each_other(self):
        """Check Windows supplement completeness independently of immutable Linux metadata."""
        for missing in ('SHA256SUMS', 'build.json', 'SHA256SUMS-windows', 'build-windows.json'):
            candidate = release_fixture('0.39.0-beta')
            candidate['assets'] = [item for item in candidate['assets'] if item['name'] != missing]
            blocked, intact = ('windows-x86_64', 'linux-x86_64') if 'windows' in missing else ('linux-x86_64', 'windows-x86_64')
            with self.subTest(missing=missing):
                with self.assertRaisesRegex(ValueError, 'unique asset'):
                    updates.platform_assets(candidate, blocked)
                updates.platform_assets(candidate, intact)

    def test_official_windows_releases_require_the_zip_and_installer_but_no_native_archive(self):
        """A Linux-only release or incomplete Windows supplement cannot supersede a usable Windows version."""
        legacy = release_fixture('0.36.4-beta')
        old_incomplete = release_fixture('0.37.0-beta')
        old_incomplete['assets'].pop()
        current = release_fixture('0.38.0-beta')
        source_asset, native = updates.platform_assets(current, 'windows-x86_64')
        self.assertEqual(source_asset['name'], 'harness-codex-0.38.0-beta-windows.zip')
        self.assertIsNone(native)
        with self.assertRaisesRegex(ValueError, 'harness-codex-ui'):
            updates.platform_assets(old_incomplete, 'windows-x86_64')
        for missing in ('windows.zip', '.ps1', 'SHA256SUMS', 'build.json'):
            broken = release_fixture('0.38.1-beta')
            broken['assets'] = [item for item in broken['assets'] if not item['name'].endswith(missing)]
            with self.subTest(missing=missing), mock.patch.object(updates, 'metadata', return_value=[legacy, old_incomplete, broken, current]):
                self.assertEqual(updates.latest_harness(target='windows-x86_64'), current)

    def test_discovery_searches_all_pages_before_selecting_a_platform_version(self):
        first = [release_fixture(f'0.37.{number}-beta', ('linux',)) for number in range(100)]
        second = [release_fixture('0.36.3-beta', ('windows',)), release_fixture('1.0.0', ('linux',))]
        for target, expected in [('windows-x86_64', 'v0.36.3-beta'), ('linux-x86_64', 'v1.0.0')]:
            with self.subTest(target=target), mock.patch.object(updates, 'metadata', side_effect=[first, second]) as metadata:
                self.assertEqual(updates.latest_harness(target=target)['tag_name'], expected)
                self.assertEqual([call.args[1] for call in metadata.call_args_list],
                                 ['releases?per_page=100', 'releases?per_page=100&page=2'])

    def test_incomplete_discovery_never_reports_a_partial_result_as_current(self):
        full_page = [release_fixture('0.36.3-beta')] * 100
        with mock.patch.object(updates, 'metadata', return_value=full_page) as metadata:
            with self.assertRaisesRegex(ValueError, 'page bound'):
                updates.latest_harness(target='linux-x86_64')
            self.assertEqual(metadata.call_count, 20)
        with mock.patch.object(updates, 'metadata', return_value=full_page) as metadata, \
                mock.patch.object(updates.time, 'monotonic', side_effect=[0, 1, 6]):
            with self.assertRaisesRegex(TimeoutError, 'discovery timed out'):
                updates.latest_harness(target='linux-x86_64', timeout=5)
            self.assertEqual(metadata.call_count, 1)
            self.assertEqual(metadata.call_args.kwargs['timeout'], 4)
        with mock.patch.object(updates, 'metadata', side_effect=[full_page, {}]):
            with self.assertRaisesRegex(ValueError, 'Invalid GitHub release list'):
                updates.latest_harness(target='linux-x86_64')
        with mock.patch.object(updates, 'metadata', return_value=[release_fixture('0.36.3-beta')]), \
                mock.patch.object(updates.time, 'monotonic', side_effect=[0, 1, 6]):
            with self.assertRaisesRegex(TimeoutError, 'discovery timed out'):
                updates.latest_harness(target='linux-x86_64', timeout=5)

    def test_host_detection_and_unsupported_architectures(self):
        for system, machine, expected in [('linux', 'x86_64', 'linux-x86_64'), ('linux', 'arm64', 'linux-aarch64'),
                                           ('win32', 'AMD64', 'windows-x86_64'), ('win32', 'ARM64', None), ('darwin', 'arm64', None)]:
            with self.subTest(system=system, machine=machine), mock.patch.object(updates.sys, 'platform', system), \
                    mock.patch.object(updates.platform, 'machine', return_value=machine):
                if expected:
                    self.assertEqual(updates.target_platform(), expected)
                else:
                    with self.assertRaisesRegex(ValueError, 'operating system and architecture'):
                        updates.target_platform()

    def test_checks_choose_the_latest_complete_release_for_each_platform_without_downloads(self):
        releases = [release_fixture('0.36.0-beta'), release_fixture('0.36.1-beta', ('linux',)),
                    release_fixture('0.37.0-beta', ('windows',)), {'tag_name': 'preview'}, {'tag_name': 'v0.036.4-beta'}, None]
        draft = release_fixture('9.0.0')
        draft['draft'] = True
        releases.append(draft)
        for target, expected in [('linux-x86_64', '0.36.1-beta'), ('linux-aarch64', '0.36.1-beta'), ('windows-x86_64', '0.37.0-beta')]:
            with self.subTest(target=target), mock.patch.object(updates, 'target_platform', return_value=target), \
                    mock.patch.object(updates, 'metadata', return_value=releases), mock.patch.object(updates, 'download') as download, \
                    mock.patch.object(dist, 'installed_status', return_value={'version': '0.35.3-beta'}):
                result = updates.check(Path('unused'))
                self.assertEqual(result['availableVersion'], expected)
                self.assertEqual(result['platform'], target)
                self.assertTrue(result['updateAvailable'])
                download.assert_not_called()

    def test_incomplete_duplicate_and_untrusted_assets_are_not_advertised(self):
        complete = release_fixture('0.36.0-beta')
        candidate = release_fixture('0.36.1-beta')
        _, native = updates.platform_assets(candidate, 'windows-x86_64')
        required = [item['name'] for item in candidate['assets'] if not item['name'].endswith(('-linux.tar.gz', '.sh'))]
        variants = []
        for name in required:
            changed = copy.deepcopy(candidate)
            changed['assets'] = [item for item in changed['assets'] if item['name'] != name]
            variants.append(changed)
        for field, value in [('digest', None), ('url', 'https://example.org/package'), ('size', 0), ('state', 'starter')]:
            changed = copy.deepcopy(candidate)
            next(item for item in changed['assets'] if item['name'] == native['name'])[field] = value
            variants.append(changed)
        changed = copy.deepcopy(candidate)
        changed['assets'].append(copy.deepcopy(native))
        variants.extend([changed, {**candidate, 'assets': None}, {**candidate, 'assets': [None]}])
        for changed in variants:
            with self.subTest(changed=changed), mock.patch.object(updates, 'metadata', return_value=[complete, changed]):
                self.assertEqual(updates.latest_harness(target='windows-x86_64')['tag_name'], 'v0.36.0-beta')

    def test_missing_platform_is_reported_as_unavailable_and_never_as_current(self):
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(updates, 'metadata', return_value=[release_fixture('0.36.1-beta', ('linux',))]), \
                mock.patch.object(dist, 'installed_status', return_value={'version': '0.36.0-beta'}):
            with self.assertRaisesRegex(ValueError, 'No complete.*windows-x86_64'):
                updates.check(Path('unused'))

    def test_legacy_installer_names_and_newer_installed_version_remain_supported(self):
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(updates, 'metadata', return_value=[release_fixture('0.35.3-beta')]), \
                mock.patch.object(dist, 'installed_status', return_value={'version': '0.36.0-beta'}):
            self.assertFalse(updates.check(Path('unused'))['updateAvailable'])


class ReleaseActivationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.old = source(self.root / 'old', '0.36.0-beta', 'a' * 40)
        self.new = source(self.root / 'new', '0.36.1-beta', 'b' * 40)
        (self.old / 'harness_cli/retired.py').write_text('old = True\n')
        self.data = self.root / 'data'
        self.before = dist.install_tool(self.old, self.data, self.root / 'bin', sys.executable)
        self.release = release_fixture('0.36.1-beta')
        self.payloads = {}
        for suffix in ('linux.tar.gz', 'windows.zip'):
            path = self.root / suffix
            if suffix.endswith('.zip'):
                with zipfile.ZipFile(path, 'w') as bundle:
                    for file in self.new.rglob('*'):
                        if file.is_file():
                            bundle.write(file, 'harness-codex-0.36.1-beta/' + file.relative_to(self.new).as_posix())
            else:
                with tarfile.open(path, 'w:gz') as bundle:
                    for file in self.new.rglob('*'):
                        if file.is_file():
                            bundle.add(file, arcname='harness-codex-0.36.1-beta/' + file.relative_to(self.new).as_posix())
            self.payload('harness-codex-0.36.1-beta-' + suffix, path.read_bytes())
        self.selected = {'updateAvailable': True, 'availableVersion': '0.36.1-beta', 'release': self.release}

    def payload(self, name, content):
        value = next(item for item in self.release['assets'] if item['name'] == name)
        value.update(size=len(content), digest='sha256:' + hashlib.sha256(content).hexdigest())
        self.payloads[value['url']] = content

    def request(self, url, **kwargs):
        return io.BytesIO(self.payloads[url])

    def test_each_platform_downloads_its_own_source_and_retains_previous_files(self):
        for target, suffix in [('linux-x86_64', 'linux.tar.gz'), ('linux-aarch64', 'linux.tar.gz'), ('windows-x86_64', 'windows.zip')]:
            data = self.root / target
            before = dist.install_tool(self.old, data, self.root / (target + '-bin'), sys.executable)
            old_bytes = files(Path(before['sourceRoot']))
            with self.subTest(target=target), mock.patch.object(updates, 'target_platform', return_value=target), \
                    mock.patch.object(updates, 'request', side_effect=self.request) as request:
                result = updates.update(data, selected=self.selected)
                expected = next(item for item in self.release['assets'] if item['name'].endswith(suffix))
                self.assertEqual([call.args[0] for call in request.call_args_list], [expected['url']])
                self.assertTrue(result['updated'])
                self.assertEqual(result['installation']['version'], '0.36.1-beta')
                self.assertFalse((Path(result['installation']['sourceRoot']) / 'harness_cli/retired.py').exists())
                self.assertEqual(files(Path(before['sourceRoot'])), old_bytes)

    def test_selected_platform_or_missing_assets_cannot_bypass_the_update_check(self):
        for selected in ({**self.selected, 'platform': 'linux-x86_64'},
                         {**self.selected, 'release': release_fixture('0.36.1-beta', ('linux',))}):
            with self.subTest(selected=selected), mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                    mock.patch.object(updates, 'download') as download:
                with self.assertRaises(ValueError):
                    updates.update(self.data, selected=selected)
                download.assert_not_called()
                self.assertEqual(dist.installed_status(self.data), self.before)

    def official_release(self):
        """Prepare a Windows ZIP with no matching versioned Codex archive."""
        new = source(self.root / 'official', '0.38.0-beta', 'c' * 40)
        self.release = release_fixture('0.38.0-beta')
        path = self.root / 'official.zip'
        with zipfile.ZipFile(path, 'w') as bundle:
            for file in new.rglob('*'):
                if file.is_file():
                    bundle.write(file, 'harness-codex-0.38.0-beta/' + file.relative_to(new).as_posix())
        self.payload('harness-codex-0.38.0-beta-windows.zip', path.read_bytes())
        return {'updateAvailable': True, 'availableVersion': '0.38.0-beta', 'release': self.release}

    def test_update_to_official_windows_downloads_only_the_source_and_keeps_integration_for_migration(self):
        """The release updater verifies the ZIP even when no versioned Windows Codex archive exists."""
        selected = self.official_release()
        expected, _ = updates.platform_assets(self.release, 'windows-x86_64')
        old_bytes = files(Path(self.before['sourceRoot']))
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(updates, 'request', side_effect=self.request) as request, \
                mock.patch.object(native_ui, 'ensure') as ensure, \
                mock.patch.object(codex_integration, 'read', return_value={'schema': 1}) as integration:
            result = updates.update(self.data, selected=selected)
        self.assertTrue(result['updated'])
        self.assertEqual(result['installation']['version'], '0.38.0-beta')
        self.assertEqual([call.args[0] for call in request.call_args_list], [expected['url']])
        self.assertEqual(integration.call_count, 2)
        self.assertEqual(files(Path(self.before['sourceRoot'])), old_bytes)
        ensure.assert_not_called()

    def test_modern_updater_migrates_legacy_receipt_once_without_requiring_old_executable(self):
        """The command migrates verified old routing settings even if the retired UI is absent."""
        selected = self.official_release()
        directory = self.data / 'native-ui/v0.36.0-beta/windows-x86_64/bin'
        sidecar = directory.parent.with_suffix('.routing.json')
        sidecar.parent.mkdir(parents=True)
        profile = str(self.root / 'user profiles.json')
        sidecar.write_text(json.dumps({'profiles': profile}))
        sidecar_record = {sidecar.relative_to(self.data).as_posix(): hashlib.sha256(sidecar.read_bytes()).hexdigest()}
        receipt = {'schema': 1, 'owner': 'harness-codex-native', 'version': self.before['version'], 'mode': 'auto',
                   'directory': str(directory), 'original': None, 'files': sidecar_record}
        (self.data / codex_integration.RECEIPT).write_text(json.dumps(receipt))
        registry = Registry((str(directory) + ';user-tools', 2))
        install = codex_integration.install
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(updates, 'check', side_effect=[selected, {'updateAvailable': False, 'status': 'up-to-date'}]), \
                mock.patch.object(updates, 'request', side_effect=self.request), mock.patch.object(native_ui, 'ensure') as legacy, \
                mock.patch.object(official_codex, 'read', return_value=None), mock.patch.object(official_codex, 'install') as official, \
                mock.patch.object(auto_relay, 'dependency'), mock.patch('harness_cli.windows_path._broadcast'), \
                mock.patch.object(codex_integration, 'install', side_effect=lambda *args: install(*args, registry=registry)) as migrate, \
                mock.patch.object(main, '_environment'), mock.patch.object(sys, 'stdout', io.StringIO()):
            for _ in range(2):
                self.assertEqual(main.main(['update', '--data-dir', str(self.data)]), 0)
        legacy.assert_not_called()
        official.assert_called_once()
        migrate.assert_called_once()
        self.assertEqual(registry.value, (str(self.data / 'codex-bin') + ';user-tools', 2))
        current = codex_integration.read(self.data)
        self.assertEqual((current['schema'], current['mode']), (2, 'auto'))
        self.assertEqual(json.loads((self.data / 'codex-relay.json').read_text())['profiles'], profile)
        self.assertTrue(sidecar_record.items() <= current['files'].items())
        self.assertFalse(directory.exists())

    def test_windows_native_failure_does_not_activate_new_tool_source(self):
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(codex_integration, 'read', return_value={'schema': 1}), \
                mock.patch.object(updates, 'request', side_effect=self.request), mock.patch.object(native_ui, 'ensure') as ensure:
            native = next(item for item in self.release['assets'] if '-ui-' in item['name'])
            self.payloads[native['url']] = b'corrupt native archive'
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                updates.update(self.data, selected=self.selected)
            ensure.assert_not_called()
            self.assertEqual(dist.installed_status(self.data), self.before)

    def prepare_native(self, commit='b' * 40):
        native = self.root / 'native'
        native_fixture(native)
        metadata = native / 'harness-ui.json'
        receipt = json.loads(metadata.read_text())
        receipt.update(version='0.36.1-beta', harnessSourceCommit=commit)
        metadata.write_text(json.dumps(receipt))
        path = self.root / 'native.tar.gz'
        native_archive(native, path)
        self.payload('harness-codex-ui-0.36.1-beta-windows-x86_64.tar.gz', path.read_bytes())
        return native

    def test_windows_native_is_verified_and_prepared_before_pointer_switch(self):
        self.prepare_native()
        ensure = native_ui.ensure
        def prepare(*args, **kwargs):
            self.assertEqual(dist.installed_status(self.data), self.before)
            return ensure(*args, **kwargs)
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(codex_integration, 'read', return_value={'schema': 1}), \
                mock.patch.object(native_ui, 'platform_key', return_value='windows-x86_64'), \
                mock.patch.object(native_ui, 'ensure', side_effect=prepare) as prepared, \
                mock.patch.object(updates, 'request', side_effect=self.request):
            result = updates.update(self.data, selected=self.selected)
            prepared.assert_called_once()
            self.assertTrue(result['updated'])
            self.assertTrue((self.data / 'native-ui/v0.36.1-beta/windows-x86_64/bin/codex.exe').is_file())

    def test_wrong_native_source_commit_is_rejected_before_preparing_or_activating(self):
        self.prepare_native('c' * 40)
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(codex_integration, 'read', return_value={'schema': 1}), \
                mock.patch.object(native_ui, 'ensure') as ensure, mock.patch.object(updates, 'request', side_effect=self.request):
            with self.assertRaisesRegex(ValueError, 'differs from the selected HarnEX source'):
                updates.update(self.data, selected=self.selected)
            ensure.assert_not_called()
            self.assertEqual(dist.installed_status(self.data), self.before)

    def test_different_cached_native_package_is_not_accepted_for_the_selected_release(self):
        native = self.prepare_native()
        metadata = native / 'harness-ui.json'
        receipt = json.loads(metadata.read_text())
        receipt['harnessSourceCommit'] = 'c' * 40
        metadata.write_text(json.dumps(receipt))
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(codex_integration, 'read', return_value={'schema': 1}), \
                mock.patch.object(native_ui, 'ensure', return_value=native / 'bin/codex.exe'), \
                mock.patch.object(updates, 'request', side_effect=self.request):
            with self.assertRaisesRegex(ValueError, 'Prepared Windows package differs'):
                updates.update(self.data, selected=self.selected)
            self.assertEqual(dist.installed_status(self.data), self.before)

    def test_concurrent_windows_integration_change_preserves_the_active_source(self):
        with mock.patch.object(updates, 'target_platform', return_value='windows-x86_64'), \
                mock.patch.object(codex_integration, 'read', side_effect=[None, {'schema': 1}]), \
                mock.patch.object(updates, 'request', side_effect=self.request):
            with self.assertRaisesRegex(ValueError, 'Windows integration changed'):
                updates.update(self.data, selected=self.selected)
            self.assertEqual(dist.installed_status(self.data), self.before)


class WindowsArchiveTests(unittest.TestCase):
    def test_unsafe_paths_links_duplicates_and_bounds_are_rejected(self):
        for mode in ('traversal', 'case', 'symlink', 'stream', 'reserved', 'file-limit', 'tree-limit', 'count-limit', 'corrupt'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                archive = root / 'source.zip'
                with zipfile.ZipFile(archive, 'w') as bundle:
                    name = {'traversal': '../outside', 'stream': 'file:stream', 'reserved': 'CON.txt'}.get(mode, 'source/file')
                    info = zipfile.ZipInfo(name)
                    if mode == 'symlink':
                        info.create_system = 3
                        info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    bundle.writestr(info, b'content')
                    if mode == 'case':
                        bundle.writestr('source/FILE', b'other')
                if mode == 'corrupt':
                    archive.write_bytes(b'not a ZIP')
                with mock.patch.object(dist, 'MAX_FILE_BYTES', 1 if mode == 'file-limit' else dist.MAX_FILE_BYTES), \
                        mock.patch.object(dist, 'MAX_TREE_BYTES', 1 if mode == 'tree-limit' else dist.MAX_TREE_BYTES), \
                        mock.patch.object(dist, 'MAX_FILES', 0 if mode == 'count-limit' else dist.MAX_FILES):
                    with self.assertRaises(ValueError):
                        updates.extract_windows(archive, root / 'output')
                self.assertFalse((root / 'outside').exists())


if __name__ == '__main__':
    unittest.main()
