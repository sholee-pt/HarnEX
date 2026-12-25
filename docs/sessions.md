# Project management and Codex CLI conversations

HarnEX creates and maintains one project-local harness. Codex CLI uses it through
its native root instructions, agents and skills. HarnEX adds no bootstrap user
turn. Its local Auto preference record contains thread IDs and booleans only;
Codex remains the owner of conversation history and resume.

```bash
cd /path/to/project
harnex init --goal-file PROJECT.md
# Press Enter after init to open Bash with ~/.bashrc loaded.
codex
codex resume
codex resume --last
codex resume SESSION_ID
# Review changed project responsibilities when needed:
harnex config --goal-file UPDATED_PROJECT.md
harnex status
harnex doctor --json
```

`init/config` preserve user text and place a separately owned block in the active
root instruction file (nonempty `AGENTS.override.md`, then `AGENTS.md`, then configured fallback names). They do not
create an override to bypass existing guidance. Existing explicit-skill projects
remain readable and migrate to a managed pointer on reviewed `config`.

## Instruction loading

Use `harnex status` and `harnex doctor --json` from the target project. A valid
manifest confirms the static file checks. The separate `instructionBudget`
estimate compares the active instruction at each directory from the nearest
Git root through the project with the on-disk `project_doc_max_bytes` setting
([Codex default of 32 KiB](https://learn.chatgpt.com/docs/agent-configuration/agents-md)).
For a plain directory the estimate starts at the selected directory. Overrides
and fallback filenames affect which file counts. A managed block near the end
can be missing or incomplete even when agents and skills are discoverable.

| Observation | First check |
| --- | --- |
| `generator-only` | Confirm the project path and finish configuration with `harnex config`. |
| `unowned-artifacts` or missing manifest | Compare the project with a complete backup and follow the recovery preview below. |
| `instructionBudget.managedBlock = at-risk` | Review parent and project instructions. Shorten repetitive guidance or deliberately raise the limit, then open a fresh Codex session. |
| `unknown` | Check configuration syntax, file types, permissions and sizes. |
| Hook trust unconfirmed | Inspect `/hooks` in that project and verify the expected definitions before approving them. |

Profiles, command-line overrides, trust, managed policy and a different start
directory can change the effective limit or document selection. HarnEX does
not automatically change those settings. Check the active instructions in
the actual session before relying on them. Static diagnostics do not measure
task quality or detect every native loading failure.

The separate 4 MiB HarnEX inspection limit covers the combined root instruction
candidates after writing. A previously oversized file with a verified managed
block has up to 64 KiB of read-side allowance for recovery when removing that
block brings the total within the limit. Preserve the original and use a
removal preview before editing a project at this limit.

## Configuration and reuse

For an existing harness, `init` without `--goal` or `--goal-file` skips the configuration conversation and retains generated artifacts, but can still prepare preferences, hooks, retrieval and Codex integration. Supplying either brief option requests a reviewed update. Full configuration requires an interactive terminal and a resolvable Codex executable even with `--json` or `--settings native`; the Windows integration resolves its verified `codex.exe` internally. Explicit executable overrides must point to a native binary. See [Windows setup prerequisites](installation.md#windows-setup-and-updates).

Normal `init --project PATH` creates a missing directory and its parents after
input and Codex preflight. `init --install-only` also allows an empty new project.
`init --dry-run` previews creation without writing anything. `config`, `status`
and `doctor` require an existing directory. Files, unresolved links and Git
metadata paths are refused; an existing selected directory alias is resolved.
Creating an empty folder does not supply a project goal: configuration may still
ask what work is intended. A later configuration failure preserves the created
folder and completed setup files for retry.

Repeated `init` also checks the installed project generator's ownership. Invalid or modified generator files stop setup before preferences, hook trust or integration changes. Inspect `harnex status` and preserve those files while resolving the reported conflict; rerunning init does not authorize overwriting them. `doctor` reports generator and Codex integration failures both in its exit status and its JSON `valid` field.

## Missing manifest and leftover instructions

Start in the intended directory on the correct host. Check the actual mount or
worktree before changing files. A copy that omits hidden directories can keep
`AGENTS.md` while losing the generated skills, agents and ownership records.
The generator receipt covers only `.agents/skills/harness/`. Hook registration
is separate from the project files.

```bash
harnex status --project /path/to/project
harnex doctor --project /path/to/project
```

- `generator-only` means the generator is installed and no project pointer or
  router conflict was detected. Use `harnex config` to complete setup.
- `unowned-artifacts` means HarnEX cannot establish ownership. A leftover marker
  in any configured root instruction file, including one hidden by an override,
  or files in the project router can cause this when the manifest is missing.
  Setup stops before requesting model work. Resolve any pending transaction first.
- If available, restore a consistent backup of the project instructions, manifest
  and generated files from the same revision. Preserve local edits and rerun
  diagnostics. Never recreate ownership by recording new hashes.

If the project must be rebuilt, **HarnEX v0.37.0-beta or later** provides a terminal-only
preview for one active root instruction file with a recognizable HarnEX block.
It requires an absent manifest, no remaining project router files and no pending
transaction. Run the following from the project root.

```bash
harnex recover-pointer
```

Read the entire proposed block, including any project-specific text between the
markers. Stop if it contains instructions you need to keep. Removing only the
two marker lines leaves stale activation instructions. Duplicate or incomplete
markers, a masked block, a changed activation template, links or remaining router
files require manual review. Inspect any remaining agents and skills separately.

To proceed, use the exact command printed by the preview with `--confirm DIGEST`.
The confirmation is bound to the project, instruction file and backup directory.
The command verifies a complete external backup before detaching the reviewed
block. Other bytes are preserved. The default directory is `~/.harnex-recovery`.
Use `--backup-dir /private/path` outside the project when needed, including when
the project itself is your home directory. Keep the backup private and retain it
until recovery has been verified.

Detaching the block does not recover missing files. Review the remaining
instructions and generate a new harness, then check the result.

```bash
harnex init
harnex status
harnex doctor
```

Start a fresh Codex CLI conversation in that directory to check native discovery.
File validation alone cannot establish that a particular conversation loaded
the components or that hooks ran.

## Shared mounts and server changes

Generated procedures use project-relative references. `.harness/context.json`
records up to 16 observed root paths and host-specific sandbox checks separately
from the manifest. Configuration records it; the registered `codex` entry point
refreshes existing context on interactive launch, including from a subdirectory.
If it finds leftover instructions or router files without a manifest, it warns
and leaves the context alone. The conversation can still open.
Raw official Codex outside the registered entry point does not run this check.
No extra model call or bootstrap user turn is added.

```bash
harnex context --project /new/mount/project
harnex context --project /new/mount/project --resolve /old/mount/project/src/model.py
# For legacy projects whose old prefix was never recorded:
harnex context --project /new/mount/project --remember-root /old/mount/project
# After host/sandbox repair:
harnex context --project /new/mount/project --refresh
# Keep native resume's working directory on the new mount too:
codex --cd /new/mount/project resume SESSION_ID
```

Resolution maps only a recorded project prefix to an existing in-project path.
It does not rewrite code, user configuration, goal documents, stored absolute
paths in old skills or native conversation history. Run reviewed `config` to
adopt relative-path guidance in old generated instructions; normal work should
verify the current file before using a historical path. Graft/Jev settings and
external source bindings remain local selections; run init/select sources on
the new host as needed rather than executing another host's saved binary path.

The Linux check runs a harmless command through the current Codex sandbox, with
two steps bounded to five seconds each. Missing PATH `bwrap` alone is inconclusive
because Codex may use a bundled helper. Results are cached for up to 24 hours and
refreshed when host/runtime/kernel-control observations change. A failure is
host-specific advice to avoid identical failing retries, never an automatic
permission bypass. Unknown, expired or other-host results are not success.
The diagnostic does not establish that every command or permission profile works.
Use the native approval path where allowed, or repair the host, then refresh.

After successful native integration, interactive Linux `init/config/reset` offers
Enter or yes to open Bash with `~/.bashrc` loaded in the selected project. This is a
child shell; `exit` returns to the original shell. A child process cannot source a
file into its parent. To stay in the original shell, decline and run `source ~/.bashrc`.
`--activate skip` omits the offer; `--activate shell` directly opens the child Bash
on an interactive terminal. JSON, redirected input/output, dry runs and
`--no-codex-integration` never open a shell.

Codex builds the instruction chain when starting a conversation. A resumed
conversation retains native history and model state. If configuration has changed,
ask Codex to re-read the project instructions; use a fresh conversation when a
new native component is unavailable. No automatic user turn is inserted to do this.

Strong integrity and compatibility checks run in `init/config/status/doctor`.
The managed `codex` integration checks tool updates and Auto capabilities before launch, without
validating or regenerating project artifacts. Generated instructions
require reporting detected managed corruption, preserving the manifest and
consulting `doctor`; ordinary source drift requires a current source read.
These instructions do not constitute a deterministic command gate or proof of
compliance. Inspect questionable installations explicitly before relying on them.

## Migration from v0.12

Run `harnex update`, then `harnex config` in each project you want to
migrate to native instruction activation. Apply the PATH change in a fresh terminal.
The old `new`, `resume` and `start` commands remain hidden compatibility aliases.
They forward to native Codex with a deprecation notice, without project validation,
GUIDE updates, metadata lookup or activation prompts. Legacy `--ui`, `--settings`
and `--reload-harness` flags do not configure native work sessions; use `/model`.

## Session settings

`init` and `config` first offer Codex defaults, Manual or Keep native settings. Use Up/Down and Enter on an interactive terminal; limited interactive terminals use numbered choices. Redirected input cannot approve a selection. Manual selection displays the chosen model and reasoning above the next step, then reviews all settings before starting. Use Left or the Back option to return to the preceding step; numbered menus also accept `b`. Back navigation preserves choices until changed and never starts a conversation. Only Enter accepts a highlighted choice. Esc and Right do nothing; Left at the first step stays there. Ctrl+C cancels. `NO_COLOR` disables color. Closed terminal input stops safely without accepting a choice.

Long choices show an ellipsis in the list. Press Tab to read the complete selected choice and its context; further Tab presses advance through detail pages and return to the list. Up/Down still changes the selected choice, and Enter accepts it. A terminal too small for the interactive controls switches to numbered choices, retaining the highlighted choice and showing the full text.

```bash
harnex init --settings auto --goal-file PROJECT.md
harnex config --settings manual
# Work-session settings are selected in native Codex:
codex
```

Codex defaults selects the catalog's recommended model and its advertised supported default reasoning level for new/configuration work. Resume reads saved settings without loading turns and preserves an available model/effort pair. If that pair is removed or unknown, it selects and reports a supported default before opening the session. No usable resume default requires manual selection. Malformed reasoning options are rejected before resuming, with guidance to use `--settings native`. This configuration choice is separate from per-request HarnEX Auto routing. It does not run a separate model to choose a model, infer pricing, or claim command-specific optimal performance. For new work, a catalog with no supported recommendation retains native settings; an empty catalog or connection failure reports an error with the `--settings native` fallback.

Manual lists visible models and supported reasoning levels from the installed Codex catalog. A removed saved model requires a current choice; a removed effort or changed model offers its supported default effort. Choices apply only to this native conversation; global settings remain unchanged. Changing a model after generating a harness does not require regenerating the harness. Supported tools, reasoning choices and output quality may differ by model.

Permissions default to the native policy. Manual choices can request read-only work, workspace/temp writes, or full access. Restricted presets request user review for extra access. Selecting full access requires a separate `[Y/n]` confirmation: Enter, `y` or `yes` approves; `n` or `no` declines. Native managed policies still apply. Rejection never triggers a broader retry or silent reviewer change. Keep native settings for custom profiles and hook trust during conversations; full init separately prepares only owned maintenance hooks as described in [maintenance setup](maintenance.md).

## Configuration progress and conversation history

`init`, `config` and applied `reset` use the native Codex App Server. Three stages show generator readiness, configuration and independent file validation. Elapsed seconds update while running. `--details` shows the model summary and session ID; `--interactive` uses the native Codex screen. Questions, incomplete outcomes and approval previews remain visible. The wrapper hides transport JSON, not the native conversation history.

```bash
harnex config --timeout 3600
harnex config --details
harnex config --resume SESSION_ID --goal "The dataset is ..."
harnex config --interactive
```

A fresh setup conversation is archived only after a completed model outcome and independently valid project files. Archiving keeps its history but removes it from the ordinary active picker. Interrupted, failed and question-waiting setup conversations stay available. A session explicitly supplied to `config --resume` is never automatically archived. Interactive fallback sessions also stay under native control. Settings discovery uses metadata APIs only and creates no conversation. Native `codex` creates work conversations and native resume reuses them. Existing historical duplicates are not automatically removed.

The default configuration deadline is 1,800 seconds. Ctrl+C, connection failure and timeout close the child connection and preserve project files for inspection. Continue incomplete setup with `config --resume SESSION_ID`. HarnEX keeps no transport transcript or project session registry.

Command/file approval uses `Approve? [Y/n]`: Enter, `y` or `yes` approves this request; `n` or `no` declines. Surrounding whitespace and letter case are ignored; other input asks again without sending a decision. The display separates the command, directory and reason, and hides unused protocol metadata and persistent-rule proposals. File diffs and additional requested access remain visible. Approval is for this request only, not a saved rule or proof of successful execution; unrestricted conversation access still requires its separate explicit confirmation. Native `failed`/`declined` outcomes are shown separately, even without an exit code, with at most the final 2,000 characters of command output. A model's final explanation is not an approval receipt. Use `codex --cd /path/to/project resume SESSION_ID` to inspect the retained conversation with native approval controls. To continue configuration through HarnEX progress, use `harnex config --project /path/to/project --resume SESSION_ID --settings native`. Host sandbox restrictions still require separate diagnosis; HarnEX never automatically grants broader access.

Interactive progress uses cyan for headings and selections, green for approval responses, yellow for declined requests or warnings, and red for execution failures. Redirected output, `TERM=dumb` and `NO_COLOR` omit color. Successful command output and transport JSON remain hidden; prompts and diagnostic outcomes are separated with blank lines.

## Project brief and guide

`--goal-file` requires an existing, nonempty regular `.md` or `.markdown` file in UTF-8, with optional BOM. Relative paths are resolved from the calling terminal's directory, independently of `--project`; use an absolute brief path when selecting another project. Omit the option when no brief exists. The old 64 KiB cap is removed. Validation streams the file; the model receives its path and instructions to inspect relevant sections in bounded chunks. Large files are not copied wholesale into the initial prompt. Native access rules still apply to files outside the project. Inline `--goal` and native argument transport retain their finite limits; use a file for a large brief.

The CLI maintains `.harness/GUIDE.md` after successful init/config. The same path is refreshed for the current tool/harness revision; unchanged content is not rewritten. A checksum marker distinguishes the unchanged CLI guide from user edits. Edited or unrelated guides are preserved, not overwritten or deleted. Existing unknown guide copies are not treated as owned. `remove` and `reset` include an unchanged owned guide in the ordinary recoverable removal transaction.

## Diagnostics and execution restrictions

Human output states that checks cover project files and contracts. `runtimeLoading: not-tested` and `taskQuality: not-measured` remain in `--json` because static validation cannot prove live component loading or task quality. They are not generation errors or counters that become successful after a fixed number of sessions. Live discovery requires an observed native session; correctness and harness benefit require a concrete task and the separate opt-in evaluation workflow. See [evaluation](evaluation.md).

During configuration, native command failures mentioning bubblewrap, namespace setup or `RTM_NEWADDR` receive host/container troubleshooting guidance. Approval-limit failures receive reviewer guidance. HarnEX does not configure bubblewrap, weaken the sandbox, or reset approval budgets. Reproduce a simple file read in native Codex under the same environment and inspect host namespace settings. In interactive work sessions, native Codex owns the error display; HarnEX does not intercept its terminal or claim to repair the host.
