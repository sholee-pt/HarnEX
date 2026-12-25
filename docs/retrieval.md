# Local code retrieval

Graft is a navigation aid for large or repeatedly explored codebases.
It does not replace source inspection, HarnEX generation, tests or transaction
checks. Small known edits can keep ordinary search. No retrieval runs on normal
turns unless the agent actually chooses the retrieval skill.

On Linux, ordinary `init` prepares and enables retrieval after the project harness
validates. An existing configured project can run the same command without
regenerating its agents or skills:

```bash
harnex init --project /path/to/project
harnex graft status --project /path/to/project
harnex graft query "where is request routing selected" --project /path/to/project
```

The first preparation downloads an official Node 22 Linux archive, verifies its
published SHA-256 and installs the reviewed `@nanonets/graft@0.18.0` package into
user-local storage. Other projects reuse this runtime without another download.
HarnEX does not install system build tools or change the global npm installation.
On minimal Linux systems, native parsers such as the Kotlin parser can require
`make` and a C++ compiler (`g++`). Have those tools available on PATH if a
parser needs compilation. The installer uses the HarnEX Python environment.
First setup needs access to nodejs.org and registry.npmjs.org and can take
several minutes. Progress includes elapsed time and npm writes a local
log on failure. A failed dependency setup does not fail an otherwise
successful project configuration. Retry without a package path:

```bash
harnex graft enable --project /path/to/project
harnex init --project /path/to/project --retrieval off
```

Explicit disable is remembered, including before the first setup; ordinary init
does not undo it. `graft enable` explicitly re-enables it. `init --dry-run` and
`init --install-only` never set up retrieval. `config` and `reset` preserve the
choice unless `--retrieval auto|off` is supplied. Automatic setup targets Linux
x86_64 and aarch64; the release smoke runs on x86_64. Other platforms retain ordinary source search.
For an already installed dependency, `graft enable --package PATH --node PATH`
keeps the manual/offline route available.

Initial activation builds a structural index and installs the small optional
`.agents/skills/harness-retrieval/SKILL.md`. If the current native conversation
does not discover the skill, open a fresh conversation or invoke the query
explicitly. Existing project agents, the manifest and root instructions are
unchanged. No new agent is required.

From v0.36.2-beta, enable and automatic setup recognize the exact bundled retrieval
skill from before the `harnex` command rename. An unchanged owned skill can be
updated. External sources and caches are reused only for the same bound project
directory and host. With path-only receipts, review the project, run
`harnex graft enable`, add any sources again and separately opt in to Jev if wanted.
An enabled preference with a missing, edited or outdated skill pauses queries
and rebuilds (`ready: false`). Review the file before enabling again. Automatic
setup respects opt-outs and does not recreate a missing previously enabled skill.
Status reads do not migrate files; `skillUpgradeRequired` reports an old receipt.
Different hosts still require locally selected runtime paths and external sources.
User-modified skills and unknown receipt hashes remain unchanged. An invalid-settings
error identifies the file and failed check; inspect that evidence before retrying.
Repeating enable without repairing an unsupported receipt does not resolve it.

The adapter calls reviewed structural library APIs directly, bypassing Graft
CLI startup, automatic version checks, init, global hooks and telemetry. It
never enables the LLM/deep pass. Graft itself sends no project inputs to a model
or hosted graph service. Init also enables [Jev shadow advice](jev.md), which can
send bounded query results to TypeSafe when a saved key or TYPESAFE_API_KEY is
available. Init offers guided key setup; only explicit new-key entry makes a
fixed non-project authentication call. Explicit Jev disable remains disabled
on later init.
Graft remains a separately installed MIT dependency;
its license is retained in that package, and it is not bundled into HarnEX.
Other versions require adapter review instead of silently guessing API behavior.

Repeated init reuses an enabled setup without probing the source tree or
rebuilding its graph. Queries refresh only when the structural fingerprint changes, reuse parse
results and return at most six hits and 12,000 characters by default. Adjust
`--limit` (1-20), `--max-chars` (512-64000) and `--timeout` (up to 240 seconds)
when needed. No hook rebuilds the index after every turn. Index misses, missing
languages, busy builds, incomplete builds and unavailable dependencies require
ordinary source search, never a blocked coding session. A structural graph is
not proof of complete runtime dependencies, data semantics or model correctness.

```bash
harnex graft rebuild --project /path/to/project
harnex graft disable --project /path/to/project
```

Rebuild explicitly reparses changed inputs with the existing extraction cache.
Disable removes only an unchanged owned retrieval skill; user modifications are
preserved. It retains the disposable index for later re-enabling. Project opt-in
and dependency provenance live in the current user's
`~/.local/share/harness-codex-retrieval/`, keyed by host, canonical project
path and filesystem identity of the project directory.
`HARNESS_GRAFT_HOME` can select a different dedicated storage directory. These
records, isolated runtime and caches survive tool uninstall, like project harnesses. A cloned
project does not authorize execution through another user's saved settings.

Character-based estimates from Graft are not reported as measured token savings.
Measure actual task correctness, elapsed time, billed tokens and rework on paired
tasks, including initial indexing and maintenance cost, before claiming benefit.
Graft automatic setup and its native release validation remain Linux-only; publication of Windows HarnEX assets does not establish Windows Graft support.

## Explicit external code

Keep the main graph scoped to the project. Attach only needed external code with a named binding:

```bash
harnex graft add /shared/library/model.py --name model-library --project /work/project
harnex graft add /shared/library/src --name shared-src --project /work/project
harnex graft query "where is prediction implemented" --project /work/project
harnex graft status --project /work/project
harnex graft remove model-library --project /work/project
```

An external binding is a local read selection, not permission to modify that code.
From v0.40.0-beta, `graft add` records whether the selection was a file or a
directory. If its type changes, the external query stops before reading the
replacement. Review the new selection and repeat the same `graft add` command
to accept it, or use `graft remove NAME` to forget it. If several selections
change, confirm them one at a time. Queries resume external search once all
typed paths are valid again. Remove missing bindings that you no longer need.

Earlier bindings without a recorded type are listed by `harnex graft status`
and skipped until individually confirmed. Other confirmed bindings can still
be queried. Their paths are retained when disabling and re-enabling retrieval.
For example, to confirm a previously selected file, review the file and run
`harnex graft add /shared/library/model.py --name model-library` in the project.

Only source-code extensions are included: at most 16 bindings, 200 files, 1 MiB per
file and 16 MiB in total. Select a narrower directory when a limit is reached.
Project ancestors, hidden metadata/environment directories and nested links are
excluded or refused. An explicitly selected directory alias is resolved first.
No automatic home/ancestor scan or external discovery takes place.

Queries retain the primary project graph and use a separate, project-specific
structural index for selected external files. Unchanged snapshots are reused;
changed files refresh on demand. Results identify original source locations.
This does not infer dependency edges between the two graphs. Missing external
sources and empty external results retain the full primary candidates and text.
Jev uses the same project candidates whether or not external sources are selected.
`--limit` bounds project hits; external retrieval can add up to half that many
hits (rounded down, at least one) when queried. The default is therefore at most
six project and three external hits. External text uses only the remaining
`--max-chars` budget and never cuts project text. When space is exhausted,
`--json` reports `externalDisplayed: false` and `truncated: true`; increase
`--max-chars` to display it. If even the external heading cannot fit, external
collection and indexing are skipped (`externalSkipped: output-budget-exhausted`),
so no external hit count is claimed. `--limit 1` still permits one external hit
when output space remains. External failures are reported in `externalWarning`
and in text when the remaining budget permits.
Snapshot cleanup failures retain the primary result and report the preserved backup
path in `externalWarning` and on terminal stderr. Inspect that exact backup before
manually removing it; a failed cleanup is not permission to delete other cache files.
External results never enter Jev network advice. Removing a binding immediately
excludes it from queries; disposable snapshots may remain in user-local cache.
Opt-ins, executable provenance and external bindings are local selections, so
reselect them after moving to another server or changing the project mount path.
Settings, Jev state, bundled Node/package roots and index bindings are partitioned by a stable local host
identity even when two servers share the same home and absolute project path.
From v0.39.0-beta a different directory at a previously configured path
receives a separate settings, graph and advice cache. A remount can also
change the directory identity. A path-only host record or a replacement
directory pauses automatic setup. Older files are preserved, including
opt-outs. To opt in, review the selected folder, run `harnex graft enable`,
select each external source again with `harnex graft add` and run
`harnex jev enable` separately if you want model advice. No executable
paths, credentials or external bindings are copied from another workspace.
An in-place change of contents within the same directory can retain its
filesystem identity. Disable retrieval before repurposing a directory.

New configuration records ownership of the unchanged static retrieval skill in
the portable context receipt. Init on a new host can reuse that file while
preparing a locally selected runtime; it does not import the old host's executable
path, credentials or external bindings. For a legacy skill without that receipt,
`harnex graft enable --adopt-skill --project PATH` explicitly adopts only
the byte-identical current or recognized pre-rename bundled skill. Modified/user-authored skills remain preserved.

Before Jev advice starts, the query rechecks Graft settings under the settings
lock. A completed disable prevents a new advice request from that older query.
An already running bounded advice call can temporarily keep the settings lock;
a disable command that reports lock contention has not completed the preference
change and can be repeated after the call finishes.

For broader adoption, compare selective retrieval on cross-file edits, interface
discovery and change-impact questions first. Upstream also provides callers,
file API and repository-map tools; this adapter currently exposes bounded query
retrieval only. Automatic prompt injection, every-turn rebuilds and the optional
LLM deep pass are not enabled. Those additions need separate evaluation of
correctness and total cost, including setup, extra context and failed attempts.
Upstream's published benchmarks use different agent/model setups and do not
establish the benefit of this HarnEX integration.

Upstream: [trailhq/Graft](https://github.com/trailhq/Graft).
