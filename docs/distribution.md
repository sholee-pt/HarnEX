# Release assets and verification

Each [GitHub Release](https://github.com/sholee-pt/HarnEX/releases) contains installation instructions and version changes directly in its body. The following names apply from v0.36.0-beta; earlier releases retain `install_harness_codex.sh` and `install_harness_codex.ps1`.

| Asset | Platform | Purpose |
| --- | --- | --- |
| `install_harnex.sh` | Linux | One-command downloader and checksum verifier |
| `harness-codex-VERSION-linux.tar.gz` | Linux | Generator, management CLI, Auto adapter and source installer |
| `install_harnex.ps1` | Windows, when separately published | PowerShell downloader and checksum verifier |
| `harness-codex-VERSION-windows.zip` | Windows, when separately published | Generator, management CLI, Auto adapter and source installer |
| `harness-codex-ui-VERSION-windows-x86_64.tar.gz` | Windows supplements before v0.38.0-beta only | Legacy native package with Auto and Windows helpers |
| `SHA256SUMS` | Linux and older combined publications | SHA-256 digests of payloads and installers |
| `build.json` | Linux and older combined publications | Exact HarnEX source commit and build metadata |
| `SHA256SUMS-windows` | Windows from v0.39.0-beta | Windows ZIP and PowerShell installer checksums |
| `build-windows.json` | Windows from v0.39.0-beta | Windows build information and matching source commit |

The latest published Linux and Windows release is [v0.36.4-beta](https://github.com/sholee-pt/HarnEX/releases/tag/v0.36.4-beta). The [Linux release workflow](https://github.com/sholee-pt/HarnEX/actions/runs/38694494047) published its four assets, and the [Windows release workflow](https://github.com/sholee-pt/HarnEX/actions/runs/38710466356) added the Windows installer, ZIP and matching native package. The release now contains the seven assets applicable to that version. Its merged [build report](https://github.com/sholee-pt/HarnEX/releases/download/v0.36.4-beta/build.json) identifies source commit `1b3e4ad03cf226e022251826ef5150eb318a1441` and lists both `linux` and `windows`; checksums cover both platforms. Later documentation commits do not replace this published source or its binaries.

On Linux and Windows x86_64, integration setup and confirmed updates obtain official Codex packages from `openai/codex`. The official archive contains the CLI and its own helpers. HarnEX validates the digest, package contents, version, and adapter capabilities. The CLI version is independent of the HarnEX version. Source snapshots generated automatically by GitHub are separate from the release installers.

## Maintainers

Build with `conda run -n harness python build/build_release.py --output PATH` from clean committed source. The default emits Linux assets only. Local inspection may use `--allow-dirty`; these artifacts cannot claim an immutable source commit. `build/release_notes.py` combines the current changelog section with `docs/release-installation.md`. Published release text is a copy, not a live Markdown-file link.

The Linux publisher requires exactly its installer, archive, `SHA256SUMS` and `build.json`. Before any GitHub request, it checks bounded regular files, both asset digests against the checksum manifest and build report, archive paths and limits, and the complete payload against the selected clean checkout's immutable source. It uploads a private copy of those verified bytes and preserves existing version tags. Source downloads and provenance checks archive only declared distribution/runtime paths, so unrelated documentation and fixtures do not consume runtime archive limits.

Repeated installed-status checks still re-read and hash every managed file, receipt and launcher. Only successful syntax/import analysis of an identical verified source hash is reused in a bounded process-local cache; local changes or a different source hash receive the existing ownership checks and fresh analysis.

Starting with v0.36.1-beta, published-release update checks select the newest complete asset set for the host OS and architecture, independently of other platforms. Linux uses its tar archive. Windows uses its ZIP and requires a matching native package only for versions before v0.38.0-beta. A source branch pin remains an explicit development channel and does not establish platform release availability. Updates stage a separate immutable source version and retain previous versions. Older Windows updaters need a one-time reinstall with the new PowerShell installer. Integration registration remains a separate recoverable step. These changes take effect only after the new updater is installed. From v0.36.4-beta, discovery follows up to 20 pages of 100 releases within the check timeout and selects by version only after the full list is read. Reaching either bound reports an unavailable check; it does not report a partial result as up to date. Earlier updaters inspect only the first page.

After confirming successful publication and the Linux installer asset, update the README's **Latest published Linux release** label and Linux installation URL, the publication summary in `docs/installation.md`, and this document's release/source references in a `[Doc]` commit without a version bump. Update the Windows installation URL only after its separate publication succeeds; retain an older URL only while those assets remain available, otherwise state that no download is available. Keep these blocks pinned to published assets while the development branch advances. Create each release with its version tag from the start; retain older version tags, assets and their version-specific installation instructions when publishing the next release. Do not rename or move version tags to track the latest release.

Checks and releases are currently on a manual hold: branch pushes do not start Actions. When authorized, dispatch the current branch's Linux workflow with `publish` disabled for checks or enabled for release. Publication requires generation/apply, installer, ownership, uninstall, immediate-previous-version upgrade checks and the official Linux terminal/production-adapter gate. The latter resolves the latest official stable package at run time, verifies its digest, exercises Auto with a synthetic local model provider, and checks that binary bytes remain unchanged. It requires the Auto menu and actual selected model/reasoning in the footer and provider requests, plus native resume/fork picker transitions without replaying inference. Failure blocks publication. No Rust compilation is part of this Linux workflow.

The Linux gate checks terminal and protocol behavior using synthetic responses. Paid account access, model quality, token savings and future Codex APIs require separate verification. Runtime capabilities are checked at launch with explicit native fallback. `build/native_ui` is retained for legacy builds and migration tests.

Each Windows release requires explicit authorization for that release only. The separate `windows-release.yml` workflow takes the exact 40-character Linux source commit, checks installation, PATH, uninstall and upgrade behavior, and exercises the official Windows CLI and authenticated Auto relay. The migration check starts from the published v0.36.4-beta installer and verifies `-Existing reuse` in a fresh shell. Publication requires a Linux release with the same version and source commit. It adds the ZIP and Windows-specific metadata, then publishes the verified PowerShell installer last. An interrupted upload can resume without replacing the existing Linux checksums, build report, installer, archive or tag. A retry rejects different bytes in a completed Windows asset. See [platform-specific installation](installation.md).

### Verification evidence

The separate Linux and Windows workflow artifacts record the runner platform,
offline CLI startup for 10 and 1,000 synthetic files, and version-transition
results. Linux reports maximum child RSS and Graft setup, reused-query and
incremental-query times separately. Windows records the installed Codex
version and public migration checks separately from the Git-based upgrade.
The two source payload sizes give a lower bound for coexistence during an
update. Allow additional space for archives, the runtime, indexes and backups.
An absent report or a skipped test is unverified. Compare measurements on
the same platform and runner class. No live prompts or keys are needed for
these performance samples.

The Windows workflow ref selects a separate validation checkout. Its resolved commit must match `source_commit` outside `test/` and `.github/workflows/windows-release.yml`; only those validation changes may differ. Even a later documentation-only commit fails that identity guard. Check the resolved ref and diff before dispatch instead of assuming the newest development branch can supplement an older Linux release. Both checkouts must remain clean. Windows release files come from `source_commit`.

Interactive prelaunch checks display their progress. Native fallback guidance explicitly identifies both unavailable features—HarnEX Auto and `/harnex/` management—and supplies terminal commands for the selected project. These messages do not change Codex arguments, settings or permissions, and do not add checks to help, automation or disabled update channels.

The Linux workflow publishes `Harness / verification` and `Harness / release` commit statuses against its exact `GITHUB_SHA`. The Windows workflow publishes `Harness / Windows release` against the selected source commit. A release alone does not create a commit checkmark or transfer passing statuses to later commits. Cancelled, skipped or failed required jobs cannot produce a successful release status. After dispatch, provide the Actions link and stop; the repository owner checks progress. Do not poll, watch or schedule monitoring without a new request.
