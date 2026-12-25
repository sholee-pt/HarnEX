#!/usr/bin/env python3
"""Record and verify Codex Harness-managed files and phase snapshots."""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import posixpath
import re
import stat
import sys
import tempfile
import tomllib
from pathlib import Path, PurePosixPath
from typing import Iterable
from urllib.parse import unquote, urlsplit

import harness_metadata
from harness_eval_lock import project_locked


BEGIN_MARKER = "<!-- harness:begin -->"
END_MARKER = "<!-- harness:end -->"
RUNTIME = harness_metadata.RUNTIME
CURRENT_SCHEMA_VERSION = harness_metadata.MANIFEST_SCHEMA_VERSION
UPGRADE_SOURCE_SCHEMA_VERSION = 4
LOCAL_ONLY_UPGRADE_SOURCE_SCHEMA_VERSION = 5
GENERATOR_VERSION = harness_metadata.HARNESS_VERSION
LEGACY_MIGRATION_GENERATOR_VERSION = "4.0"
TRANSACTION_JOURNAL_RELATIVE = ".harness/transaction.json"
TRANSACTION_SCHEMA_VERSION = harness_metadata.TRANSACTION_SCHEMA_VERSION
MODE_RE = re.compile(r"^0[0-7]{3}$")
DEFAULT_FILE_MODE = 0o644
PROJECT_CONFIG_RELATIVE = ".codex/config.toml"
PROJECT_CONFIG_MAX_BYTES = 1024 * 1024
DEFAULT_INSTRUCTION_CANDIDATES = ("AGENTS.override.md", "AGENTS.md")
INSTRUCTION_INSPECTION_LIMIT = 4 * 1024 * 1024
OWNED_POINTER_RECOVERY_LIMIT = 64 * 1024
INSTRUCTION_EVIDENCE_SCOPE = "instruction-user-content"


class StateError(ValueError):
    pass


def workspace_root(value: Path) -> Path:
    """Resolve an explicitly selected workspace; managed children stay no-follow."""
    path = Path(value).expanduser()
    if any(part.rstrip(' .').casefold() == '.git' for part in path.parts):
        raise StateError('Project must not be inside Git metadata')
    try:
        root = path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise StateError(f'Project must name an existing directory with a resolvable path: {path}') from exc
    if not root.is_dir():
        raise StateError(f'Project must name an existing directory: {path}')
    if any(part.rstrip(' .').casefold() == '.git' for part in root.parts):
        raise StateError('Project must not resolve inside Git metadata')
    return root


def checked_absolute(value: Path) -> Path:
    path = Path(os.path.abspath(Path(value).expanduser()))
    for entry in reversed((path, *path.parents)):
        if os.path.lexists(entry):
            info = entry.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise StateError(f'Path must not contain a symlink or reparse point: {entry}')
    return path


def external_location(value: Path) -> Path:
    """Canonicalize external parents, never hide a linked output/store/input leaf."""
    path = Path(value).expanduser()
    try:
        return checked_absolute(path.parent.resolve() / path.name)
    except (OSError, RuntimeError) as exc:
        raise StateError(f'Cannot resolve path parent: {path.parent}') from exc


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def native_entrypoints(paths: Iterable[str]) -> set[str]:
    return {path for path in paths if re.fullmatch(r"\.codex/agents/[^/]+\.toml|\.agents/skills/[^/]+/skill\.md", path.casefold())}


def undeclared_entrypoints(paths: Iterable[str], topology: dict) -> list[str]:
    declared = {item["path"] for kind in ("agents", "skills")
                for item in (topology.get(kind, []) if isinstance(topology.get(kind, []), list) else [])
                if isinstance(item, dict) and isinstance(item.get("path"), str)}
    return sorted(native_entrypoints(paths) - declared)


def missing_markdown_references(root: Path, artifacts: dict[str, str]) -> list[str]:
    """Check generated support links; project source drift has separate diagnostics."""
    errors = []
    planned = set(artifacts)
    planned.update(str(parent) for name in artifacts for parent in PurePosixPath(name).parents)
    for name, content in artifacts.items():
        if not name.endswith(".md"):
            continue
        body = re.sub(r"(?ms)^\s*(`{3,}|~{3,})[^\n]*\n.*?^\s*\1\s*$", "", content)
        body = re.sub(r"(`+).*?\1", "", body)
        for match in re.finditer(r"\[[^\]\n]+\]\((?:<([^>\n]+)>|([^\s)]+))(?:\s+\"[^\"\n]*\")?\)", body):
            target = match.group(1) or match.group(2)
            if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith(("/", "#")):
                continue
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path or parsed.path.startswith("/"):
                continue
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(parsed.path)))
            if not relative.startswith((".agents/skills/", ".codex/agents/")):
                continue
            try:
                path = resolve_inside(root, relative)
                if relative in planned or path.exists():
                    continue
                errors.append(f"missing local Markdown reference in {name}: {target}")
            except (OSError, StateError) as exc:
                errors.append(f"invalid local Markdown reference in {name}: {target}: {exc}")
    return errors


class EvidenceSnapshot:
    """Bounded, single-validation cache for source evidence, never write preconditions."""

    def __init__(self, limit: int = 16 * 1024 * 1024):
        self.limit = limit
        self.size = 0
        self.files: dict[Path, tuple[tuple, bytes, str]] = {}
        self.line_counts: dict[str, int] = {}

    @staticmethod
    def signature(path: Path) -> tuple:
        value = path.stat()
        return (value.st_dev, value.st_ino, value.st_mode, value.st_size, value.st_mtime_ns, value.st_ctime_ns)

    def read(self, path: Path) -> tuple[bytes, str]:
        before = self.signature(path)
        saved = self.files.get(path)
        if saved is not None and saved[0] == before:
            return saved[1], saved[2]
        if saved is not None:
            self.size -= len(saved[1])
            del self.files[path]
        content = path.read_bytes()
        if self.signature(path) != before:
            raise OSError(f"source evidence changed while reading: {path.name}")
        digest = digest_bytes(content)
        if self.size + len(content) <= self.limit:
            self.files[path] = (before, content, digest)
            self.size += len(content)
        return content, digest

    def line_count(self, path: Path) -> int:
        content, digest = self.read(path)
        if digest in self.line_counts:
            return self.line_counts[digest]
        count = len(content.decode("utf-8").splitlines())
        if path in self.files:
            self.line_counts[digest] = count
        return count

    def verify(self) -> None:
        # Metadata is only a fast hint. Re-read before leaving this pass, including
        # same-size edits with restored timestamps. Never reuse this cache on apply.
        for path, (_, content, _) in self.files.items():
            if path.read_bytes() != content:
                raise OSError(f"source evidence changed during validation: {path.name}")


def mode_text(mode: int) -> str:
    if not isinstance(mode, int) or isinstance(mode, bool) or not 0 <= mode <= 0o777:
        raise StateError(f"file mode must contain only permission bits: {mode!r}")
    return f"{mode:04o}"


def parse_mode(value: object, label: str = "file mode") -> int:
    if not isinstance(value, str) or not MODE_RE.fullmatch(value):
        raise StateError(f"{label} must be a four-digit octal string such as '0644'")
    return int(value, 8)


def current_mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def mode_matches(path: Path, expected: int) -> bool:
    return os.name == "nt" or current_mode(path) == expected


def sync_directory(path: Path) -> bool:
    """Best-effort persistence for directory entry changes on POSIX filesystems."""
    if os.name == "nt":
        return False
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        if exc.errno in {errno.EACCES, errno.EINVAL, errno.ENOTSUP}:
            return False
        raise
    try:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            if exc.errno in {errno.EINVAL, errno.ENOTSUP}:
                return False
            raise
    finally:
        os.close(descriptor)
    return True


def io_path(path: Path) -> Path:
    """Use one extended Windows spelling for I/O and containment comparisons."""
    if os.name == "nt":
        absolute = str(path.absolute())
        if not absolute.startswith("\\\\?\\"):
            path = Path("\\\\?\\UNC\\" + absolute[2:] if absolute.startswith("\\\\") else "\\\\?\\" + absolute)
    return path


def file_identity(path: Path) -> list[int]:
    """Identify the file object across a same-directory rename."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400 or not info.st_ino:
        raise StateError(f"Cannot establish regular file identity: {path}")
    return [info.st_dev, info.st_ino]


def _matches_write_target(path: Path, expected: tuple[str, int]) -> bool:
    """Check the bytes and permissions of a regular file without accepting aliases."""
    identity = file_identity(path)
    return (digest_bytes(path.read_bytes()) == expected[0] and mode_matches(path, expected[1])
            and file_identity(path) == identity)


def _exchange_file(staged: Path, target: Path) -> Path:
    """Atomically replace the target, retaining the displaced file for verification."""
    if os.name == "nt":
        backup = staged.with_name(staged.name + ".previous")
        if os.path.lexists(backup):
            raise StateError(f"Replacement backup already exists: {backup}")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        replace = kernel.ReplaceFileW
        replace.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                            ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
        replace.restype = ctypes.c_int
        if not replace(str(target), str(staged), str(backup), 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
        return backup
    if sys.platform.startswith("linux"):
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is not None:
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(-100, os.fsencode(staged), -100, os.fsencode(target), 2):  # RENAME_EXCHANGE
                error = ctypes.get_errno()
                if error in {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EXDEV}:
                    raise StateError(
                        f"Cannot safely update {target}. Use a filesystem supporting renameat2(RENAME_EXCHANGE). "
                        "Inspect any pending transaction before retrying."
                    )
                raise OSError(error, os.strerror(error), str(target))
            return staged
    raise StateError("Use Linux with renameat2(RENAME_EXCHANGE) support or Windows with ReplaceFileW for safe project updates.")


def move_exclusive(source: Path, target: Path) -> None:
    """Move a file or directory without replacing a concurrent destination."""
    if os.name == "nt":
        io_path(source).rename(io_path(target))
        return
    if sys.platform.startswith("linux"):
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is not None:
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1):  # RENAME_NOREPLACE
                error = ctypes.get_errno()
                raise OSError(error, os.strerror(error), str(target))
            return
    raise StateError("Safe moves require Linux with renameat2(RENAME_NOREPLACE) support or Windows.")


def _publish_link(staged: Path, target: Path) -> None:
    """Create a same-directory POSIX name without replacing a concurrent file."""
    try:
        os.link(staged, target, follow_symlinks=False)
    except OSError as exc:
        if exc.errno in {errno.ENOSYS, errno.ENOTSUP, errno.EPERM, errno.EXDEV}:
            raise StateError(
                f"Cannot safely create {target}. Select a writable filesystem supporting same-directory hard links. "
                "Inspect any pending transaction before retrying."
            ) from exc
        raise


def atomic_write_bytes(path: Path, data: bytes, *, mode: int | None = None, create: bool = False,
                       expected: tuple[str, int] | None = None, before_publish=None) -> None:
    """Publish prepared bytes, optionally reserving a new path or guarding an update."""
    parent = path.parent
    path = io_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.harness-",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(data)
            if mode is not None and os.name != "nt":
                os.fchmod(temporary.fileno(), mode)
            temporary.flush()
            os.fsync(temporary.fileno())
        staged = Path(temporary_name)
        if before_publish is not None:
            before_publish(staged)
        if create:
            if os.name == "nt":
                staged.rename(path)
                temporary_name = None
            else:
                _publish_link(staged, path)
        elif expected is not None:
            if not _matches_write_target(path, expected):
                raise StateError(f"File changed before replacement: {path}")
            displaced = _exchange_file(staged, path)
            # Once exchanged the temporary path can contain someone else's bytes.
            temporary_name = None
            if not _matches_write_target(displaced, expected):
                raise StateError(f"File changed at replacement; displaced file preserved at {displaced}")
            displaced.unlink()
        else:
            os.replace(temporary_name, path)
            temporary_name = None
        sync_directory(parent)
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def resolve_inside(root: Path, relative: str, *, must_exist: bool = False) -> Path:
    validate_managed_path(relative)
    if not isinstance(relative, str) or "\\" in relative:
        raise StateError(f"managed path must use POSIX separators: {relative!r}")
    if any(ord(character) < 32 or ord(character) == 127 for character in relative):
        raise StateError(f"managed path must not contain control characters: {relative!r}")
    candidate_rel = PurePosixPath(relative)
    if (
        candidate_rel.is_absolute()
        or candidate_rel.as_posix() != relative
        or any(part in {".", ".."} for part in candidate_rel.parts)
    ):
        raise StateError(f"managed path must be a normalized relative path: {relative}")
    resolved_root = root.resolve()
    candidate = resolved_root
    for part in candidate_rel.parts:
        candidate = candidate / part
        try:
            metadata = io_path(candidate).lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode) or (
            getattr(metadata, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise StateError(f"managed path uses a symlink or reparse point: {relative}")
    # Concurrent parent creation can make Windows realpath retain a \\?\ prefix.
    resolved_candidate = io_path(candidate.resolve())
    boundary_root = io_path(resolved_root)
    if resolved_candidate == boundary_root or boundary_root not in resolved_candidate.parents:
        raise StateError(f"managed path escapes workspace root: {relative}")
    candidate = resolved_root / resolved_candidate.relative_to(boundary_root)
    if must_exist and not io_path(candidate).is_file():
        raise StateError(f"managed file is missing: {relative}")
    return candidate


def portable_path_key(relative: str) -> tuple[str, ...]:
    if not isinstance(relative, str) or "\\" in relative:
        raise StateError(f"managed path must use POSIX separators: {relative!r}")
    if any(ord(character) < 32 or ord(character) == 127 for character in relative):
        raise StateError(f"managed path must not contain control characters: {relative!r}")
    path = PurePosixPath(relative)
    if (
        path.is_absolute()
        or path.as_posix() != relative
        or any(part in {".", ".."} for part in path.parts)
    ):
        raise StateError(f"managed path must be a normalized relative path: {relative}")
    return tuple(part.casefold() for part in path.parts)


def validate_managed_path(relative: str) -> None:
    parts = portable_path_key(relative)
    reserved = {"con", "prn", "aux", "nul"} | {f"{prefix}{number}" for prefix in ("com", "lpt") for number in range(1, 10)}
    for part in parts:
        if part.endswith((".", " ")) or any(c in ':<>"|?*' for c in part) or part.split(".", 1)[0] in reserved:
            raise StateError(f"nonportable managed path: {relative}")


def validate_evidence_relative(relative: str) -> tuple[str, ...]:
    """Reject control metadata before an evidence path is resolved or read."""
    key = portable_path_key(relative)
    if key and (".git" in key or key[0] == ".harness"):
        raise StateError(
            f"evidence path uses a reserved control namespace: {relative}"
        )
    return key


def resolve_lexical_regular_inside(
    root: Path,
    relative: str,
    *,
    must_exist: bool = False,
    label: str = "file",
) -> tuple[Path, bool]:
    """Resolve a regular file without following lexical symlink/reparse components."""
    key = portable_path_key(relative)
    original_parts = PurePosixPath(relative).parts
    if len(key) != len(original_parts):
        raise StateError(f"{label} path is not portable: {relative}")
    resolved_root = root.resolve()
    candidate = resolved_root
    exists = True
    for index, part in enumerate(original_parts):
        candidate = candidate / part
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            exists = False
            continue
        except OSError as exc:
            raise StateError(f"could not inspect {label} path: {relative}") from exc
        attributes = getattr(metadata, "st_file_attributes", 0)
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if stat.S_ISLNK(metadata.st_mode) or (
            reparse_flag and attributes & reparse_flag
        ):
            raise StateError(
                f"{label} path uses a symlink or reparse point: {relative}"
            )
        if index < len(original_parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            raise StateError(f"{label} path has a non-directory ancestor: {relative}")
        if index == len(original_parts) - 1 and not stat.S_ISREG(metadata.st_mode):
            raise StateError(f"{label} path is not a regular file: {relative}")
    resolved = resolve_inside(resolved_root, relative)
    present = exists and resolved.exists()
    if must_exist and not present:
        raise StateError(f"{label} path does not exist: {relative}")
    return resolved, present


def project_instruction_candidates(root: Path, *, settings: dict | None = None) -> list[str]:
    """Resolve on-disk fallback settings without launching Codex or changing trust."""
    candidates = list(DEFAULT_INSTRUCTION_CANDIDATES)
    root = root.resolve()
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    except RuntimeError as exc:
        raise StateError("Cannot determine the Codex home for instruction discovery") from exc
    if not home.is_absolute():
        raise StateError("CODEX_HOME must be absolute for instruction discovery")
    # POSIX account homes can be mount aliases. Keep the Codex directory and
    # config file themselves subject to the same no-link checks as before.
    if os.name == "posix":
        home = external_location(home)
    project_roots = [root]
    if not os.path.lexists(root / ".git"):
        for parent in root.parents:
            project_roots.append(parent)
            if os.path.lexists(parent / ".git"):
                break
        else:
            project_roots = [root]
    if settings is not None:
        settings.update(roots=list(reversed(project_roots)), limit=32768, source="default")
    locations = ([] if os.name == "nt" else [Path("/etc/codex/config.toml")])
    locations += [home / "config.toml", *(parent / PROJECT_CONFIG_RELATIVE for parent in reversed(project_roots))]
    fallbacks = []
    seen = set()
    for config_path in locations:
        if config_path in seen:
            continue
        seen.add(config_path)
        path = checked_absolute(config_path)
        try:
            if not stat.S_ISREG(path.stat().st_mode):
                raise StateError("Codex instruction config must be a regular file")
            with path.open("rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise StateError("Codex instruction config must be a regular file")
                config_bytes = stream.read(PROJECT_CONFIG_MAX_BYTES + 1)
            if len(config_bytes) > PROJECT_CONFIG_MAX_BYTES:
                raise StateError("Codex instruction config exceeds the size limit")
            config = tomllib.loads(config_bytes.decode("utf-8"))
        except FileNotFoundError:
            continue
        except StateError:
            raise
        except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
            raise StateError("invalid or unreadable Codex instruction config") from exc
        if settings is not None and "project_doc_max_bytes" in config:
            limit = config["project_doc_max_bytes"]
            if type(limit) is not int or limit < 0:
                raise StateError("Invalid project_doc_max_bytes")
            settings.update(limit=limit, source="config.toml")
        configured = config.get("project_doc_fallback_filenames", fallbacks)
        if not isinstance(configured, list) or any(
            not isinstance(value, str) for value in configured
        ):
            raise StateError(
                "project_doc_fallback_filenames must be an array of filenames"
            )
        for fallback in configured:
            validate_managed_path(fallback)
            key = portable_path_key(fallback)
            if len(key) != 1 or key[0] == ".git":
                raise StateError(
                    "project_doc_fallback_filenames entries must be root filenames"
                )
        fallbacks = configured
    seen_names = {os.path.normcase(value) for value in candidates}
    for fallback in fallbacks:
        if os.path.normcase(fallback) not in seen_names:
            candidates.append(fallback)
            seen_names.add(os.path.normcase(fallback))
    return candidates


def instruction_budget(root: Path) -> dict:
    """Estimate project instruction visibility without reading model input or changing trust."""
    settings = {}
    report = {"state": "unknown", "runtimeLoading": "not-tested", "estimate": True}
    try:
        root = root.resolve()
        candidates = project_instruction_candidates(root, settings=settings)
        limit = settings["limit"]
        report.update(limitBytes=limit, limitSource=settings["source"])
        total = 0
        remaining = INSTRUCTION_INSPECTION_LIMIT + OWNED_POINTER_RECOVERY_LIMIT
        for directory in settings["roots"]:
            for name in candidates:
                path, present = resolve_lexical_regular_inside(directory, name, label="instruction budget")
                if not present:
                    continue
                if path.stat().st_size > remaining:
                    raise StateError("Instruction budget estimate exceeds inspection limit")
                with path.open("rb") as stream:
                    data = stream.read(remaining + 1)
                remaining -= len(data)
                if remaining < 0:
                    raise StateError("Instruction changed during inspection")
                if not data.decode("utf-8").strip():
                    continue
                if directory == root:
                    report["instructionFile"] = name
                    begin = data.find(BEGIN_MARKER.encode())
                    end = data.find(END_MARKER.encode())
                    if 0 <= begin < end:
                        report.update(blockStartBytes=total + begin, blockEndBytes=total + end + len(END_MARKER))
                total += len(data)
                break
        report.update(projectBytes=total, state="within-limit" if total <= limit else "at-risk")
        report["managedBlock"] = ("not-found" if "blockEndBytes" not in report else
                                  "at-risk" if report["blockEndBytes"] > limit else "within-limit")
        if total > limit or ("blockEndBytes" not in report and total >= limit):
            report.update(state="at-risk", guidance="Project instructions may be truncated. Review parent instructions and project_doc_max_bytes before relying on the harness.")
    except (OSError, ValueError, RuntimeError):
        report["guidance"] = "Cannot estimate project instruction loading. Check readable instructions and Codex settings."
    return report


def is_instruction_relative(root: Path, relative: object) -> bool:
    if not isinstance(relative, str) or len(PurePosixPath(relative).parts) != 1:
        return False
    if relative in DEFAULT_INSTRUCTION_CANDIDATES:
        return True
    try:
        return relative in project_instruction_candidates(root)
    except (OSError, StateError):
        return False


def check_instruction_capacity(root: Path, relative: str, proposed: str) -> None:
    """Check the combined root inspection budget with the proposed pointer in place."""
    size = len(proposed.encode("utf-8"))
    for candidate in project_instruction_candidates(root):
        if candidate != relative:
            path, exists = resolve_lexical_regular_inside(root, candidate, label="project instruction")
            if exists:
                size += path.stat().st_size
    if size > INSTRUCTION_INSPECTION_LIMIT:
        raise StateError("Planned root instructions exceed the 4 MiB inspection limit. Reduce the project instructions before applying.")


def marked_instructions(root: Path) -> list[str]:
    """Find even partial pointers, including ones masked by a higher-priority instruction."""
    marked = []
    remaining = INSTRUCTION_INSPECTION_LIMIT + OWNED_POINTER_RECOVERY_LIMIT
    pointer = None
    for relative in project_instruction_candidates(root):
        try:
            (root / relative).lstat()
        except FileNotFoundError:
            continue
        path, present = resolve_lexical_regular_inside(root, relative, label="project instruction")
        if not present:
            continue
        with path.open("rb") as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise StateError("Root instruction marker check exceeds the 4 MiB inspection limit.")
        if BEGIN_MARKER.encode() in data or END_MARKER.encode() in data:
            marked.append(relative)
            pointer = data
    if remaining < OWNED_POINTER_RECOVERY_LIMIT:
        # Older generators could push a previously valid project past the limit.
        # Allow inspection/removal only for the excess covered by one verified block.
        _, manifest = load_manifest(root)
        records = (manifest or {}).get("managedFiles")
        owned = [entry for entry in records if isinstance(entry, dict) and entry.get("kind") == "managed-block"] if isinstance(records, list) else []
        if len(marked) == len(owned) == 1 and owned[0].get("path") == marked[0]:
            block = extract_managed_block(pointer.decode("utf-8")).encode("utf-8")
            if owned_content_matches(block, "managed-block", owned[0].get("sha256")):
                remaining += len(block)
        if remaining < OWNED_POINTER_RECOVERY_LIMIT:
            raise StateError("Root instruction marker check exceeds the 4 MiB inspection limit.")
    return marked


def has_router_content(root: Path, *, excluding=()) -> bool:
    """Distinguish leftover files from empty scaffolding retained after removal."""
    pending = [resolve_inside(root, ".agents/skills/project-harness")]
    inspected = 0
    while pending:
        path = pending.pop()
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            if stat.S_ISREG(info.st_mode) and path.relative_to(root).as_posix() in excluding:
                continue
            return True
        for child in path.iterdir():
            inspected += 1
            if inspected > 5000:
                raise StateError("Project router inventory exceeds the inspection limit.")
            pending.append(child)
    return False


def has_project_boundary(root: Path) -> bool:
    """Stop ancestor searches at the closest installation, including damaged ones."""
    for folder, names in ((".harness", ("manifest.json", "context.json", "GUIDE.md", "transaction.json", "transactions", "removals")),
                          (".agents/skills/harness", (".harness-install.json", "SKILL.md"))):
        try:
            (root / folder.split("/")[0]).lstat()
        except FileNotFoundError:
            continue
        directory = resolve_inside(root, folder)
        for name in names:
            try:
                (directory / name).lstat()
                return True
            except FileNotFoundError:
                continue
        if folder.startswith(".agents") and has_router_content(root):
            return True
    return bool(marked_instructions(root))


def unowned_artifact_errors(root: Path) -> list[str]:
    """Explain why a missing manifest cannot be treated as a fresh project."""
    errors = []
    try:
        router = has_router_content(root)
        if router:
            errors.append("Project router files exist without .harness/manifest.json. Preserve them and restore the matching installation or review them manually.")
        marked = marked_instructions(root)
        for relative in marked:
            guidance = "Restore the matching files or review them manually."
            if not router and len(marked) == 1 and relative == active_instruction_relative(root):
                guidance = "Restore the matching files or preview 'harnex recover-pointer' in the project root."
            errors.append(f"Harness markers in {relative} have no ownership record. {guidance} Do not strip only the markers.")
    except (OSError, StateError) as exc:
        errors.append(f"Cannot verify project ownership: {exc}")
    return errors


def instruction_user_content(content: bytes) -> bytes:
    """Keep user bytes exactly, excluding only one complete Harness pointer."""
    begin, end = BEGIN_MARKER.encode("utf-8"), END_MARKER.encode("utf-8")
    if begin not in content and end not in content:
        return content
    if content.count(begin) != 1 or content.count(end) != 1:
        raise StateError("instruction evidence contains incomplete or duplicate Harness markers")
    start = content.index(begin)
    finish = content.find(end, start)
    if finish < 0:
        raise StateError("instruction evidence Harness markers are out of order")
    return content[:start] + content[finish + len(end):]


def evidence_content(root: Path, entry: dict, content: bytes) -> bytes:
    scope = entry.get("contentScope")
    if "contentScope" not in entry:
        return content
    if scope != INSTRUCTION_EVIDENCE_SCOPE:
        raise StateError("unsupported evidence contentScope")
    if not is_instruction_relative(root, entry.get("path")):
        raise StateError("instruction-user-content evidence requires a configured root instruction")
    result = instruction_user_content(content)
    if not result.strip():
        raise StateError("instruction evidence requires nonempty user content")
    return result


def validate_file_namespace(paths: Iterable[str], *, label: str = "managed paths") -> None:
    entries: list[tuple[str, tuple[str, ...]]] = []
    for relative in paths:
        key = portable_path_key(relative)
        for previous, previous_key in entries:
            if key == previous_key:
                raise StateError(
                    f"{label} contains a portable path collision: {previous!r} and {relative!r}"
                )
            if (
                len(previous_key) < len(key)
                and key[: len(previous_key)] == previous_key
            ) or (
                len(key) < len(previous_key)
                and previous_key[: len(key)] == key
            ):
                raise StateError(
                    f"{label} contains a file/child path conflict: {previous!r} and {relative!r}"
                )
        entries.append((relative, key))


def normalize_relative(root: Path, value: str) -> str:
    path = resolve_inside(root, value, must_exist=True)
    return path.relative_to(root.resolve()).as_posix()


def extract_managed_block(text: str) -> str:
    if text.count(BEGIN_MARKER) != 1 or text.count(END_MARKER) != 1:
        raise StateError("managed block markers must each occur exactly once")
    start = text.index(BEGIN_MARKER)
    end = text.find(END_MARKER, start)
    if end < 0:
        raise StateError("managed block markers are out of order")
    return text[start:end + len(END_MARKER)]


def content_for_entry(path: Path, kind: str) -> bytes:
    if kind == "file":
        return path.read_bytes()
    if kind == "managed-block":
        block = extract_managed_block(path.read_bytes().decode("utf-8"))
        return block.encode("utf-8")
    raise StateError(f"unsupported managed entry kind: {kind}")


def owned_content_matches(content: bytes, kind: str, expected: str) -> bool:
    if digest_bytes(content) == expected:
        return True
    if kind == "managed-block":
        # Earlier receipts hashed TextIO's universal-newline view. New receipts
        # retain exact bytes, while those existing ownership records stay valid.
        normalized = content.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        return digest_bytes(normalized.encode("utf-8")) == expected
    return False


def load_manifest(root: Path) -> tuple[Path, dict | None]:
    path, present = resolve_lexical_regular_inside(root, ".harness/manifest.json", label="manifest")
    if not present:
        return path, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StateError(f"invalid manifest: {exc}") from exc
    if not isinstance(data, dict):
        raise StateError("manifest root must be an object")
    return path, data


def transaction_status(root: Path) -> dict | None:
    try:
        path, present = resolve_lexical_regular_inside(root, TRANSACTION_JOURNAL_RELATIVE, label="transaction journal")
        if not present:
            for name, state in (("removals", "orphaned-removal-workspace"), ("transactions", "orphaned-workspace")):
                if resolve_inside(root, ".harness/" + name).exists():
                    return {"state": state, "detail": f".harness/{name} exists without a transaction journal"}
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, StateError, UnicodeError, json.JSONDecodeError) as exc:
        return {"state": "invalid", "detail": str(exc)}
    if not isinstance(data, dict):
        return {"state": "invalid", "detail": "transaction journal root is not an object"}
    if not isinstance(data.get("state"), str):
        return {"state": "invalid", "detail": "transaction state must be text"}
    if data["state"] in {"orphaned-workspace", "orphaned-removal-workspace"}:
        return {"state": "invalid", "detail": "an existing journal cannot identify an orphaned workspace"}
    return {
        "state": data.get("state", "invalid"),
        "transactionId": data.get("transactionId"),
    }


def validate_runtime(manifest: dict) -> None:
    generator = manifest.get("generator")
    if not isinstance(generator, dict):
        raise StateError("manifest generator must be an object")
    recorded = generator.get("runtime")
    if recorded != RUNTIME:
        raise StateError(f"manifest runtime is {recorded!r}, expected {RUNTIME!r}")


def active_instruction_relative(root: Path, *, max_bytes: int | None = None) -> str:
    """Return the root instruction file Codex will prefer or safely preserve."""
    candidates = project_instruction_candidates(root)
    first_existing: str | None = None
    remaining = max_bytes
    for relative in candidates:
        path, present = resolve_lexical_regular_inside(
            root, relative, label="project instruction"
        )
        if not present:
            continue
        if first_existing is None:
            first_existing = relative
        try:
            if remaining is None:
                content = path.read_text(encoding="utf-8")
            else:
                if path.stat().st_size > remaining:
                    raise StateError("project instruction selection exceeds the inventory byte budget")
                with path.open("rb") as stream:
                    data = stream.read(remaining + 1)
                if len(data) > remaining:
                    raise StateError("project instruction selection exceeds the inventory byte budget")
                remaining -= len(data)
                content = data.decode("utf-8")
            if content.strip():
                return relative
        except (OSError, UnicodeError) as exc:
            raise StateError(f"project instruction is not UTF-8: {relative}") from exc
    return first_existing or "AGENTS.md"


def entry_status(root: Path, entry: dict) -> dict:
    relative = entry.get("path")
    kind = entry.get("kind", "file")
    expected = entry.get("sha256")
    if not isinstance(relative, str) or not isinstance(expected, str):
        return {"path": relative, "kind": kind, "state": "invalid-entry"}
    try:
        path = resolve_inside(root, relative)
        if not path.is_file():
            return {"path": relative, "kind": kind, "state": "missing"}
        content = content_for_entry(path, kind)
        actual = digest_bytes(content)
        expected_mode = entry.get("mode")
        if kind == "file" and expected_mode is not None:
            parsed_mode = parse_mode(expected_mode, f"managed mode for {relative}")
            if not mode_matches(path, parsed_mode):
                return {
                    "path": relative,
                    "kind": kind,
                    "state": "modified-mode",
                    "sha256": actual,
                    "mode": mode_text(current_mode(path)),
                }
    except (OSError, UnicodeError, StateError) as exc:
        return {"path": relative, "kind": kind, "state": "invalid", "detail": str(exc)}
    state = "unchanged" if owned_content_matches(content, kind, expected) else "modified"
    return {"path": relative, "kind": kind, "state": state, "sha256": actual}


def _validate_state_manifest(manifest: dict) -> None:
    """Reject malformed ownership records before status, recording or migration."""
    validate_runtime(manifest)
    version = manifest.get("schemaVersion")
    if type(version) is not int or not 1 <= version <= CURRENT_SCHEMA_VERSION:
        raise StateError(f"unsupported manifest schemaVersion: {version!r}")
    entries = manifest.get("managedFiles")
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise StateError("managedFiles must be an array of objects")


def status_report(root: Path) -> dict:
    transaction = transaction_status(root)
    _, manifest = load_manifest(root)
    if manifest is None:
        return {
            "runtime": RUNTIME,
            "manifest": "missing",
            "transaction": transaction,
            "errors": unowned_artifact_errors(root),
            "files": [],
            "counts": {},
        }
    _validate_state_manifest(manifest)
    entries = manifest["managedFiles"]
    managed_paths = [
        entry.get("path")
        for entry in entries
        if isinstance(entry.get("path"), str)
    ]
    validate_file_namespace(managed_paths, label="manifest managedFiles")
    files = [entry_status(root, entry) for entry in entries]
    counts: dict[str, int] = {}
    for item in files:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    return {
        "runtime": RUNTIME,
        "manifest": "present",
        "transaction": transaction,
        "files": files,
        "counts": counts,
    }


def build_entries(root: Path, files: Iterable[str], block_files: Iterable[str]) -> list[dict]:
    files = list(files)
    block_files = list(block_files)
    validate_file_namespace([*files, *block_files], label="managed files")
    entries: list[dict] = []
    seen: set[str] = set()
    for kind, values in (("file", files), ("managed-block", block_files)):
        for value in values:
            relative = normalize_relative(root, value)
            if relative in seen:
                raise StateError(f"duplicate managed path: {relative}")
            seen.add(relative)
            path = resolve_inside(root, relative, must_exist=True)
            entry = {
                "path": relative,
                "kind": kind,
                "sha256": digest_bytes(content_for_entry(path, kind)),
            }
            if kind == "file":
                entry["mode"] = mode_text(current_mode(path))
            entries.append(entry)
    return sorted(entries, key=lambda item: item["path"])


@project_locked
def record_manifest(root: Path, files: list[str], block_files: list[str]) -> dict:
    """Record initial ownership only in an empty template outside a pending transaction."""
    if transaction_status(root) is not None:
        raise StateError("cannot record while a Harness transaction is pending; recover it first")
    manifest_path, manifest = load_manifest(root)
    if manifest is None:
        raise StateError("create .harness/manifest.json from the bundled template before recording files")
    _validate_state_manifest(manifest)
    if manifest["managedFiles"]:
        raise StateError(
            "managed files are already recorded; use harness_apply.py so existing hashes are checked before update"
        )
    manifest["managedFiles"] = build_entries(root, files, block_files)
    atomic_write_text(
        manifest_path,
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        mode=current_mode(manifest_path),
    )
    return manifest


@project_locked
def migrate_manifest(root: Path) -> dict:
    """Migrate a supported, intact legacy manifest under the project transaction lock."""
    if transaction_status(root) is not None:
        raise StateError("cannot migrate while a Harness transaction journal exists; recover it first")
    manifest_path, manifest = load_manifest(root)
    if manifest is None:
        raise StateError("missing .harness/manifest.json")
    _validate_state_manifest(manifest)
    version = manifest["schemaVersion"]
    if version in {
        UPGRADE_SOURCE_SCHEMA_VERSION,
        LOCAL_ONLY_UPGRADE_SOURCE_SCHEMA_VERSION,
        CURRENT_SCHEMA_VERSION,
        harness_metadata.PREVIOUS_MANIFEST_SCHEMA_VERSION,
    }:
        return manifest
    if version not in {1, 2, 3}:
        raise StateError(f"unsupported manifest schemaVersion: {version!r}")

    report = status_report(root)
    if has_conflict(report["files"]):
        raise StateError("cannot migrate a manifest while managed files are modified, missing, or invalid")

    if version == 1:
        managed_blocks = [
            entry.get("path")
            for entry in manifest.get("managedFiles", [])
            if isinstance(entry, dict) and entry.get("kind") == "managed-block"
        ]
        if len(managed_blocks) > 1:
            raise StateError("schema v1 manifest contains multiple managed instruction blocks")

        project = manifest.get("project")
        if not isinstance(project, dict):
            raise StateError("manifest project must be an object")
        project.setdefault(
            "rationale",
            {
                "summary": "Migrated from schema v1; regenerate the harness to record detailed topology rationale.",
                "uncertainties": [],
            },
        )
        manifest["instructionFile"] = (
            managed_blocks[0] if managed_blocks else active_instruction_relative(root)
        )

    def migrate_evidence(values: object, label: str) -> list[dict]:
        if not isinstance(values, list) or not values:
            raise StateError(f"{label} must contain evidence before schema 4 preparation")
        migrated: list[dict] = []
        for index, value in enumerate(values):
            if not isinstance(value, str) or not value.strip():
                raise StateError(f"{label}[{index}] is not a legacy file path")
            path = resolve_inside(root, value)
            if not path.is_file():
                raise StateError(f"{label}[{index}] does not exist: {value}")
            migrated.append(
                {
                    "path": value,
                    "sha256": digest_bytes(path.read_bytes()),
                    "claim": "Migrated from a legacy evidence path; review semantic support.",
                }
            )
        return migrated

    project = manifest.get("project")
    if not isinstance(project, dict):
        raise StateError("manifest project must be an object")
    project["evidence"] = migrate_evidence(project.get("evidence"), "project.evidence")
    topology = manifest.get("topology")
    if not isinstance(topology, dict):
        raise StateError("manifest topology must be an object")
    for kind in ("skills", "agents"):
        items = topology.get(kind)
        if not isinstance(items, list):
            raise StateError(f"manifest topology.{kind} must be an array")
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise StateError(f"manifest topology.{kind}[{index}] must be an object")
            item["evidence"] = migrate_evidence(
                item.get("evidence"), f"topology.{kind}[{index}].evidence"
            )

    managed_files = manifest.get("managedFiles")
    if not isinstance(managed_files, list):
        raise StateError("manifest managedFiles must be an array")
    for entry in managed_files:
        if not isinstance(entry, dict) or entry.get("kind", "file") != "file":
            continue
        relative = entry.get("path")
        if not isinstance(relative, str):
            raise StateError("managed file path must be text")
        path = resolve_inside(root, relative, must_exist=True)
        entry["mode"] = mode_text(current_mode(path))

    generator = manifest.get("generator")
    if not isinstance(generator, dict):
        raise StateError("manifest generator must be an object")
    generator["version"] = LEGACY_MIGRATION_GENERATOR_VERSION
    manifest["schemaVersion"] = UPGRADE_SOURCE_SCHEMA_VERSION
    manifest["application"] = {
        "mode": "journaled",
        "transactionSchemaVersion": TRANSACTION_SCHEMA_VERSION,
    }
    atomic_write_text(
        manifest_path,
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        mode=current_mode(manifest_path),
    )
    return manifest


def snapshot_data(root: Path, files: list[str]) -> dict:
    entries = build_entries(root, files, [])
    return {"schemaVersion": 1, "files": entries}


def evidence_data(root: Path, paths: list[str]) -> dict:
    records: list[dict] = []
    seen: set[str] = set()
    for value in paths:
        relative = normalize_relative(root, value)
        if relative in seen:
            raise StateError(f"duplicate evidence path: {relative}")
        seen.add(relative)
        path = resolve_inside(root, relative, must_exist=True)
        entry = {"path": relative}
        if is_instruction_relative(root, relative):
            entry["contentScope"] = INSTRUCTION_EVIDENCE_SCOPE
        entry["sha256"] = digest_bytes(evidence_content(root, entry, path.read_bytes()))
        records.append(entry)
    return {"schemaVersion": 1, "evidence": records}


def _snapshot_replacement(path: Path) -> tuple[str, int]:
    """Authorize explicit updates only to a complete existing phase snapshot."""
    raw = path.read_bytes()
    try:
        previous = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise StateError("Refusing to replace an unrecognized snapshot") from exc
    if (not isinstance(previous, dict) or set(previous) != {"schemaVersion", "files"}
            or type(previous["schemaVersion"]) is not int or previous["schemaVersion"] != 1
            or not isinstance(previous["files"], list) or not previous["files"]):
        raise StateError("Refusing to replace an unrecognized snapshot")
    entries = previous["files"]
    for entry in entries:
        if (not isinstance(entry, dict) or set(entry) != {"kind", "path", "sha256", "mode"}
                or entry["kind"] != "file" or not isinstance(entry["sha256"], str)
                or not re.fullmatch("[a-f0-9]{64}", entry["sha256"])):
            raise StateError("Refusing to replace an invalid snapshot entry")
        parse_mode(entry["mode"])
        validate_managed_path(entry["path"])
    validate_file_namespace([item["path"] for item in entries], label="snapshot")
    return digest_bytes(raw), current_mode(path)


def write_snapshot(root: Path, output: str, files: list[str], *, replace: bool = False) -> dict:
    """Create a separate snapshot without overwriting inputs, metadata or unrelated files."""
    root = workspace_root(root)
    key = portable_path_key(output)
    if (any(part in {".git", ".hg", ".svn"} for part in key)
            or key[:2] in {(".harness", "transaction.json"), (".harness", "manifest.json"),
                          (".harness", "transactions"), (".harness", "removals")}):
        raise StateError("Snapshot output uses a reserved control path")
    validate_file_namespace([output, *files], label="snapshot inputs and output")
    output_path, exists = resolve_lexical_regular_inside(root, output, label="snapshot output")
    if exists and not replace:
        raise StateError("Snapshot output exists. Select a new path or use --replace-snapshot for a previous snapshot.")
    if exists and any(output_path.samefile(resolve_inside(root, item, must_exist=True)) for item in files):
        raise StateError("Snapshot output aliases an input file")
    expected = _snapshot_replacement(output_path) if exists else None
    data = snapshot_data(root, files)
    atomic_write_bytes(output_path, (json.dumps(data, indent=2) + "\n").encode("utf-8"),
                       mode=expected[1] if exists else 0o600, create=not exists, expected=expected)
    return data


def verify_snapshot(root: Path, snapshot: str) -> dict:
    snapshot_path = resolve_inside(root, snapshot, must_exist=True)
    try:
        data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"invalid snapshot: {exc}") from exc
    if not isinstance(data, dict) or type(data.get("schemaVersion")) is not int or data["schemaVersion"] != 1:
        raise StateError("snapshot root must be a schemaVersion 1 object")
    entries = data.get("files")
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise StateError("snapshot files must be an array of objects")
    results = [entry_status(root, entry) for entry in entries]
    return {"snapshot": snapshot_path.relative_to(root.resolve()).as_posix(), "files": results}


def has_conflict(states: Iterable[dict]) -> bool:
    return any(item.get("state") != "unchanged" for item in states)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    status_parser = subparsers.add_parser("status")
    status_parser.add_argument("--root", default=".")

    record_parser = subparsers.add_parser("record")
    record_parser.add_argument("--root", default=".")
    record_parser.add_argument("--file", action="append", default=[])
    record_parser.add_argument("--block-file", action="append", default=[])

    migrate_parser = subparsers.add_parser("migrate")
    migrate_parser.add_argument("--root", default=".")

    snapshot_parser = subparsers.add_parser("snapshot")
    snapshot_parser.add_argument("--root", default=".")
    snapshot_parser.add_argument("--output", required=True)
    snapshot_parser.add_argument("--replace-snapshot", action="store_true", help="Allow replacement of a validated phase snapshot")
    snapshot_parser.add_argument("--file", action="append", required=True)

    verify_parser = subparsers.add_parser("verify-snapshot")
    verify_parser.add_argument("--root", default=".")
    verify_parser.add_argument("--snapshot", required=True)

    evidence_parser = subparsers.add_parser("evidence")
    evidence_parser.add_argument("--root", default=".")
    evidence_parser.add_argument("--path", action="append", required=True)

    args = parser.parse_args()
    root = Path(args.root).resolve()
    if not root.is_dir():
        parser.error(f"workspace root is not a directory: {root}")

    try:
        if args.command == "status":
            report = status_report(root)
            print(json.dumps(report, indent=2, ensure_ascii=False))
            return 2 if has_conflict(report["files"]) or report["transaction"] or report.get("errors") else 0
        if args.command == "record":
            manifest = record_manifest(root, args.file, args.block_file)
            print(json.dumps({"recorded": len(manifest["managedFiles"])}, indent=2))
            return 0
        if args.command == "migrate":
            manifest = migrate_manifest(root)
            print(json.dumps({"schemaVersion": manifest["schemaVersion"]}, indent=2))
            return 0
        if args.command == "snapshot":
            data = write_snapshot(root, args.output, args.file, replace=args.replace_snapshot)
            print(json.dumps({"snapshotted": len(data["files"]), "output": args.output}, indent=2))
            return 0
        if args.command == "evidence":
            data = evidence_data(root, args.path)
            print(json.dumps(data, indent=2, ensure_ascii=False))
            return 0
        report = verify_snapshot(root, args.snapshot)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 2 if has_conflict(report["files"]) else 0
    except (OSError, UnicodeError, StateError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
