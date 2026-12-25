"""Write deterministic archives, standalone installers and checksum reports."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import tarfile
import zipfile


def render_bootstraps(templates: dict[str, bytes], version: str) -> dict[str, bytes]:
    """Bind standalone downloaders to the version of the archives being built."""
    rendered = {}
    for name, pattern, assignment in (
        ('install_harnex.sh', r'^VERSION=([^\r\n]+)$', 'VERSION=' + version),
        ('install_harnex.ps1', r"^\$version = '([^'\r\n]+)'$", "$version = '" + version + "'"),
    ):
        text = templates[name].decode('utf-8').replace('\r\n', '\n')
        previous = re.findall(pattern, text, re.M)
        if len(previous) != 1:
            raise ValueError(f'Expected exactly one version declaration in {name}')
        text = re.sub(pattern, lambda _: assignment, text, flags=re.M)
        if name.endswith('.ps1'):
            help_version = 'HarnEX ' + previous[0] + ' Windows installer.'
            if text.count(help_version) != 1:
                raise ValueError('Windows installer help must match its version declaration')
            text = text.replace(help_version, 'HarnEX ' + version + ' Windows installer.')
        rendered[name] = text.encode('utf-8')
    return rendered


def windows_metadata(report: dict) -> dict[str, bytes]:
    """Bind Windows-only installation metadata to the verified source and immutable assets."""
    windows = {field: report[field] for field in ('runtime', 'version', 'commit', 'developmentBuild', 'files',
                                                  'windowsArtifact', 'windowsSha256', 'windowsBootstrapSha256')}
    windows['platforms'] = ['windows']
    sums = (f"{windows['windowsSha256']}  {windows['windowsArtifact']}\n"
            f"{windows['windowsBootstrapSha256']}  install_harnex.ps1\n")
    return {'build-windows.json': (json.dumps(windows, indent=2) + '\n').encode('utf-8'),
            'SHA256SUMS-windows': sums.encode('utf-8')}


def write_artifacts(output: Path, version: str, commit: str | None,
                    files: dict[str, bytes], bootstraps: dict[str, bytes], *, platform: str = 'linux') -> dict:
    if platform not in ('linux', 'both'):
        raise ValueError('Build platform must be linux or both')
    bootstraps = render_bootstraps(bootstraps, version)
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / f"harness-codex-{version}-linux.tar.gz"
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(f"harness-codex-{version}/{name}")
            info.size = len(data)
            info.mode = 0o755 if name in {"install.sh", "harness.py"} else 0o644
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))
    with artifact.open("xb") as stream:
        with gzip.GzipFile(fileobj=stream, filename="", mode="wb", mtime=0) as compressed:
            compressed.write(content.getvalue())
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    bootstrap = output / "install_harnex.sh"
    with bootstrap.open("xb") as stream:
        stream.write(bootstraps["install_harnex.sh"])
    bootstrap.chmod(0o755)
    bootstrap_digest = hashlib.sha256(bootstraps["install_harnex.sh"]).hexdigest()
    report = {"runtime": "codex", "version": version, "commit": commit, "developmentBuild": commit is None,
              "platforms": ['linux'] if platform == 'linux' else ['linux', 'windows'],
              "artifact": str(artifact), "sha256": digest, "bootstrapSha256": bootstrap_digest, "files": len(files)}
    sums = f"{digest}  {artifact.name}\n{bootstrap_digest}  {bootstrap.name}\n"
    if platform == 'both':
        windows = output / f"harness-codex-{version}-windows.zip"
        with zipfile.ZipFile(windows, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name, data in sorted(files.items()):
                info = zipfile.ZipInfo(f"harness-codex-{version}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        windows_digest = hashlib.sha256(windows.read_bytes()).hexdigest()
        windows_bootstrap = output / "install_harnex.ps1"
        windows_bootstrap.write_bytes(bootstraps[windows_bootstrap.name])
        windows_bootstrap_digest = hashlib.sha256(windows_bootstrap.read_bytes()).hexdigest()
        sums += f"{windows_digest}  {windows.name}\n{windows_bootstrap_digest}  {windows_bootstrap.name}\n"
        report.update(windowsArtifact=str(windows), windowsSha256=windows_digest,
                      windowsBootstrapSha256=windows_bootstrap_digest)
    with (output / "SHA256SUMS").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(sums)
    # Keep local paths in the caller's result and publish portable asset names.
    published = {**report, "artifact": artifact.name}
    if platform == 'both':
        published["windowsArtifact"] = windows.name
        for name, payload in windows_metadata(published).items():
            with (output / name).open('xb') as stream:
                stream.write(payload)
    with (output / "build.json").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(published, indent=2) + "\n")
    return report
