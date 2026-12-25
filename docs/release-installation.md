### Linux installation

```bash
curl -fsSL https://github.com/sholee-pt/HarnEX/releases/download/v{version}/install_harnex.sh | sh
harnex --version
# Existing tool installation:
harnex update
# Review existing project artifacts when configuration needs updating:
harnex config --project /path/to/project
```

Default Linux installation prepares the isolated tool environment, official Codex CLI integration and PATH. Open a new shell with the installation prompt, or run `source ~/.bashrc` in the current shell. Codex CLI handles login. Start project work in its terminal with `codex`; use `codex resume` for an existing conversation. Enter `/harnex/` to choose project initialization or another management action.

From v0.36.3-beta, installation asks reuse/reset only when a verified tool installation exists. Shared PATH registration alone proceeds as a fresh install without that question. Command files without a verified installation and invalid tool directories are preserved and reported for inspection. Explicit `--existing reuse|reset` remains available for an existing installation; reset preserves project harnesses.

Official Codex is downloaded independently during integration setup and confirmed updates. The Linux terminal gate runs on x86_64. Linux aarch64 package resolution is supported separately. Windows x86_64 assets require a separately authorized and verified supplement. Use the Windows installer only when this release lists both the PowerShell installer and the Windows ZIP.

The Windows installer registers HarnEX and official Codex on user PATH. Choose `-Existing reuse` for the one-time migration from older Windows integrations. Older updaters that require a matching HarnEX UI archive cannot discover the new release format. Open a new PowerShell window and run `codex`, then select Project → Init in `/harnex/`. Use `-NoCodexIntegration` for a tool-only install. Published updates select complete releases for the current OS and architecture. Explicit source branch pins follow that branch.

### Release assets and verification

| Asset | Purpose |
| --- | --- |
| `install_harnex.sh` | Linux downloader and isolated tool setup |
| `harness-codex-{version}-linux.tar.gz` | Generator, CLI and source installer |
| `SHA256SUMS` | Checksums of the downloadable assets |
| `build.json` | Exact HarnEX source commit and platforms |

Linux publication requires installation, upgrade and official TUI/production-adapter checks. These establish tested behavior with synthetic model responses, not paid account compatibility, model quality or token savings. The installer verifies the archive automatically. For manually downloaded Linux assets, download the matching `SHA256SUMS` and use `sha256sum --check --ignore-missing SHA256SUMS` in the download directory; confirm an `OK` result for each selected asset. Windows users can compare `Get-FileHash -Algorithm SHA256` results with the matching manifest. Interactive managed `codex` launches offer updates for published Codex and HarnEX releases before opening a conversation; downloads require your selection.

Use `harnex uninstall` to review tool removal and confirm with Enter, `y` or `yes`; decline with `n` or `no`. Project harnesses and native conversation history are preserved. Shared command directories can retain their PATH registration so other programs remain available; that alone does not mean the tool is still installed.
