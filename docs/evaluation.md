# Quality evaluation and local evidence

Evaluation purge removes evaluation records while preserving active pending runs and opaque registry identities. Stable identities prevent retained operations evidence and concurrent writes from becoming unreachable. New operations records are scoped to the selected workspace rather than its enclosing Git repository; older shared records are retained separately and are not attributed to a workspace automatically.

## Optional Local Operations Evidence

The current HarnEX can observe long-running interactive use without treating one CLI session as one task. Each `UserPromptSubmit` turn becomes a separate pseudonymous work item. Subagent lifecycle events, enum-only execution and agent-selection assessments, verification state, outcome, and an optional relationship to an earlier turn are attached to that work item. Explicit acceptance, correction, refinement, follow-up, reopened work, cancellation, or an unrelated new task can therefore be distinguished inside the same session.

This mode is disabled until the user explicitly installs the user-level hook. Generate a candidate configuration first:

```shell
harnex helper harness_ops hooks-template
```

If `~/.codex/hooks.json` does not exist, it may be created explicitly with `--output ~/.codex/hooks.json`. Existing hook files are never overwritten; merge the printed entries manually and review or trust them with `/hooks`. The handler ignores directories without a current project-local HarnEX manifest, so installing the user hook does not turn every filesystem directory into a HarnEX workspace.

The hook stores no raw prompt, response, transcript, agent name, or absolute path. Local HMAC references and finite enums are written only to the user-local HarnEX state directory. Completion is not treated as success, agent-reported success is not user acceptance, and missing evidence remains `unknown`. Operations evidence never changes topology or regenerates agents automatically.

An annotation can explicitly link a recurring harness concern or a particular maintenance change using the [maintenance options](maintenance.md#change-outcomes-and-recovery). This reuses an existing work-item observation rather than adding another per-turn evaluator. The bridge does not infer a persistent defect from an ordinary task failure, enable maintenance, or automatically apply a comparison proposal. Model/runtime differences remain separate context groups and descriptive observations never establish causal benefit.

```shell
harnex helper harness_ops audit --root TARGET_WORKSPACE
harnex helper harness_ops purge --root TARGET_WORKSPACE
```

An audit reports task-level routing, agent use, verification, adverse outcomes, later correction or reopen relationships, and evidence gaps. It is a review signal rather than proof of semantic quality. See [operations-evidence.md](../.agents/skills/harness/references/operations-evidence.md) for trust, privacy, retention, and interpretation rules.


## Optional Evaluation

The current HarnEX can record local metadata for an explicitly requested run, compare isolated with/without-Harness arms, attribute results only to a plan-bound declared or preassigned configuration delta, ingest structured observations, and probe change-discipline decisions against synthetic cases. The delta comes from immutable arm configuration snapshots; it does not prove that every declared route, agent, skill, or policy was used at runtime. Evaluation is disabled by default and does not change generation, ownership, apply, recovery, operations evidence, or runtime-teamplay validation behavior.

```shell
harnex helper harness_eval run \
  --root TARGET_REPOSITORY \
  --task-file TASK.txt \
  --sandbox read-only

harnex helper harness_eval list

harnex helper harness_eval add-observation \
  --run RUN_ID \
  --report OBSERVATION.json

harnex helper harness_eval view \
  --run RUN_ID

harnex helper harness_eval change-discipline-suite \
  --root TARGET_REPOSITORY \
  --cases test/fixtures/evaluation/change-discipline-cases.json
```

Run records distinguish measured empty sets, unavailable values, and non-applicable concepts. Schema 2 separately records declared configuration, expected execution, runtime discovery, and observed execution. Raw prompts, reports, component names, transcripts, commands, paths, source content, and JSONL events are not written to HarnEX evaluation state. `--ephemeral` prevents local Codex rollout persistence; service-side processing still follows the configured Codex account and provider policy.

The `view` output includes a presentation-only `usageSummary` that preserves selected measurements, reported-only values, missing counters, conflicts, and partial coverage. Terminal-event counters do not establish parent-only, all-child, or account-wide usage. HarnEX does not sum overlapping counters or infer billing cost. Comparison plans can select `input-tokens`, `cached-input-tokens`, `output-tokens`, and `reasoning-output-tokens` individually; these are counter comparisons, not total-cost attribution. See [capture-provenance.md](../.agents/skills/harness/references/capture-provenance.md). Existing records and comparison view fingerprints are not rewritten by this display supplement.

The change-discipline suite checks a model's declared decision and behavior tags for four synthetic cases: material ambiguity, a one-line direct change, a file-scoped bug fix, and verification-first handling of a reproducible bug. It is a classification probe, not proof that a later code-editing run followed the declared behavior. Use `--validate-only` to validate the fixture without invoking Codex.

See [evaluation-contract.md](../.agents/skills/harness/references/evaluation-contract.md) for the boundary, [run-record-schema.md](../.agents/skills/harness/references/run-record-schema.md) for schemas, and [evaluation-isolation.md](../.agents/skills/harness/references/evaluation-isolation.md) before paired runs.

Paired runs require a clean Git-root source with a valid compatible project-local HarnEX installation, exactly one registered worktree, untracked Harness-managed outputs, and Comparison Plan Schema 2. These are optional evaluation preconditions; they do not restrict generation. The user chooses the source Git exclusion/cleanliness policy, since generation no longer installs one. The evaluator verifies and snapshots manifest-managed files, every manifest-referenced evidence file, and bounded project context that can alter Codex behavior: root instruction candidates, `.codex/config.toml`, unmanaged `.codex/agents/*.toml`, and unmanaged `.agents/skills/**`. It then creates two independent local clones at that commit, removes every remote, and gives each clone its own Git metadata and exclusion file. Tracked, ignored, and untracked evidence and project context are materialized identically in both arms. All destinations in both arms are checked before the first write, including lexical symlink, Windows reparse-point, directory-collision, and namespace conflicts. Evidence under `.git/**` or `.harness/**` is rejected before content is read or hashed.

The baseline removes generated-only instruction files completely, then re-runs the same root instruction discovery used during generation so an existing fallback can become active. If a managed instruction file also contains preserved user content but its exact pre-install bytes are unavailable, that content remains in both arms and the comparison records `baseline-instruction-provenance-unavailable`, making it descriptive rather than eligible for concrete attribution. Immediately before clean synthetic pre-task commits are created, the evaluator rechecks evidence and project-context bytes and modes, absence of baseline HarnEX state, treatment validity, remote removal, source commits, allowed changed paths, and instruction selection. Ignored context is literal force-added to both task bases, and the indexed blob and executable bit are verified so later fingerprints measure changes to those paths. A present `.codex/config.toml` is preserved and hashed, but materialization is not proof that Codex effectively loaded it: until a deterministic load receipt exists, the pair records `project-config-load-unverified`, remains partial, and cannot support concrete configuration attribution. Likewise, unmanaged custom-agent files are preserved symmetrically, but their registry discovery, selected configuration layer, external skill references, and MCP dependencies are not inferred from file presence. A pair containing them records `project-agent-load-unverified` and remains descriptive until deterministic discovery and selected-agent dependency receipts exist. User and project rules are intentionally disabled by `--ignore-rules`; project hooks are not enabled by this evaluator. Paired runs accept `--repetitions` and an `--order` policy of `randomized`, `counterbalanced`, `baseline-first`, or `harness-first`. Task fingerprinting and patch-scope measurement occur immediately after Codex exits. Verification profiles must not change repository content, `HEAD`, symbolic `HEAD`, index entries, or porcelain status; a changed or non-quiescent repository is retained descriptively with partial comparability and a `verification-repository-state-mutated` gap. Verification runs in a dedicated process group and its cleanup must be confirmed. Known HarnEX skills in user, compatibility, Codex-home, or readable POSIX admin locations downgrade isolation; a dirty dedicated `CODEX_HOME` is rejected. Fixed arm order is retained as an explicit confounder. Windows cleanup cannot verify already orphaned descendants and therefore remains unverified per run; a matching user-local receipt alone cannot establish complete isolation.

Default `paired-run --dry-run` validates source prerequisites without cloning and separately reports project-context discovery, project-config presence, custom-agent count, `projectConfigMaterialized: false`, effective configuration and agent-load status, dependency-verification status, and an unobserved remote-retention result. Add `--validate-materialization` to create disposable clones, reconstruct both arms, verify their task bases, and report exact context materialization and the actually observed no-remote result without invoking Codex or writing evaluation state.

Structured reports use raw logical component IDs only as user-owned input. Ingest validates those IDs against the immutable configuration snapshot attached to that run, stores only local HMAC pseudonyms, and never copies the report. Observations are create-only supplements, replacements, or terminal withdrawals. Annotation Schema 2 similarly maintains one active user-outcome chain. The `view` command computes current selected values, field-specific provenance, protocol deviations, and conflicts without persisting a second source of truth.

Patch-scope evaluation is optional. A user-owned profile declares allowed path scopes and budgets; rename and copy operations count both affected paths. If untracked files exist while a line budget is active, completeness is conservatively partial because their line count is not inferred. The run stores only its digest, counts, and pseudonymous path references. It verifies path scope, not semantic minimality.

Concrete positive or negative configuration attribution requires `propose --comparison-plan PLAN.json`. The plan hash and attribution target must match every included comparison. Proposal support counts only complete comparisons made from independent Run pairs; partial comparisons remain individually inspectable but are excluded from pair counts, direction statistics, and candidates. Reusing either Run in the same attribution group excludes every connected comparison instead of selecting a favorable subset. A changed Observation or Annotation makes its older Comparison stale, while a new Comparison over the same Run pair is allowed when the Derived View fingerprints differ. If more than one concrete-eligible evaluation stratum remains, `propose` requires an explicit `--evaluation-stratum SHA256` instead of choosing a favorable group; a well-formed fingerprint that is absent from the matching comparisons is an error rather than a no-change proposal. Without a verified plan, or with a descriptive-only target, HarnEX emits only an experiment suggestion or no-change record and leaves the candidate empty. When a plan declares patch scope, both arms must have a complete matching measurement and stay within the declared limits; incomplete or violated scope remains descriptive evidence but cannot support a concrete proposal.


## Validation

The generator includes standard-library-only Python tools. Run them through the dedicated Conda environment:

```shell
harnex helper inventory .
harnex helper harness_state evidence --root . --path PATH_TO_EVIDENCE
harnex helper harness_state status --root .
harnex helper harness_plan_builder --root . --input DRAFT_PLAN.json --output PLAN.json
harnex helper harness_apply --root . --plan PATH_TO_PLAN.json --dry-run
harnex helper harness_apply --root . --inspect-transaction
harnex helper harness_apply --root . --recover
harnex helper harness_apply --root . --clean-orphaned-transaction
harnex helper validate_harness .
harnex helper validate_runtime_plan --root . --plan PATH_TO_RUNTIME_PLAN.json
harnex helper validate_coordination_packet --root . --plan PATH_TO_RUNTIME_PLAN.json --packet PATH_TO_PACKET.json
harnex helper harness_runtime_receipt --root . --plan PATH_TO_RUNTIME_PLAN.json --jsonl PATH_TO_CODEX_EVENTS.jsonl --public-profile codex-public-jsonl-core-v1 --control-plane-report PATH_TO_CONTROL_PLANE_REPORT.json --codex-cli-version 0.152.1 --execution-mode persistent --repository-id repo-0123456789abcdef --harness-commit 0123456789abcdef0123456789abcdef01234567 --salt-file PATH_TO_TEMPORARY_SALT
harnex helper harness_relay_receipt --root . --plan PATH_TO_RUNTIME_PLAN.json --receipt PATH_TO_RELAY_RECEIPT.json
harnex helper evaluate_topology --plan PATH_TO_PLAN.json --golden PATH_TO_GOLDEN.json
harnex helper harness_eval --help
conda run -n harness python -m unittest discover -s test -v
```

Inventory Schema 5 reports the selected workspace kind, bounded scan coverage, Conda manifests, conservative file roles, known nested Git boundaries, and research-output directories separately. Known output directories are excluded from content classification by default and may be inspected deliberately with `--include-artifacts`. Scan uncertainty never changes the selected root. Existing instruction precedence and the instruction path HarnEX could safely manage are reported separately.

`evaluate_topology.py` validates only the persistent topology contract and reports `evidenceValidated: false`. It does not replace the evidence, ownership, and no-write checks performed by `harness_apply.py --dry-run`.

Use `--recover` only when status or a failed apply reports a pending journal.
Use `--inspect-transaction` before maintenance. `--clean-orphaned-transaction`
removes only empty staging directories when no journal exists. Preserve any
remaining files for manual review. A phase snapshot requires a new output
path separate from its inputs. Use `--replace-snapshot` only for an existing
validated phase snapshot.

On Windows the installed `harnex helper harness_eval` can select the verified
native Codex executable for live capture. Set `--codex-binary` to the full
path of a native `codex.exe` to pin a specific executable. The preflight and
capture use the same path. A bare executable name is resolved only in
absolute `PATH` entries. Missing executables, relative paths and batch
launchers stop the evaluation before a child process starts. Preflight
checks the full names of the required `codex exec` options.

If Windows Conda raises `UnicodeEncodeError` while forwarding a child-process error, inspect transaction status before retrying and rerun the diagnostic with `conda run --no-capture-output -n harness python ...`. This keeps the required environment while exposing the original HarnEX result.

The current HarnEX uses Manifest Schema 7, Artifact Contract 2, Inventory Schema 5, and Root Context Schema 3. Authoring Contract 3, generation Plan Schema 3, Transaction Schema 2, runtime-plan Schema 1, coordination-packet Schema 1, relay-receipt Schema 1, Runtime Receipt Schema 2, and Evaluation Schema 2 remain unchanged. Operations Event Schema 1 remains separate user-local evidence. Supported historical evaluation records remain readable descriptively. Concrete attribution requires a compatible measurement contract and complete, independent, plan-verified pairs; it does not require release-number equality. New records explicitly declare `runtime.evaluationContract: schema2-parser1-attribution4`, which also binds each comparison arm to its actual managed agent and skill content. Reference-set comparisons ignore order and distinguish complete from partial observations. A partial subset is not evidence that an expected component was absent; a positively observed unexpected component still constitutes a deviation. Compatible partial observations can combine without claiming complete coverage. Earlier attribution2/3 and implicit-contract records remain readable without rewriting their receipts, but are not retroactively eligible under the new semantics. Unknown contracts or parser semantics are excluded. Runtime/version strata remain separate, so compatibility never pools evidence across versions automatically. Paired evaluation accepts validated installations with the supported project artifact contract. Persistent topology is not changed by runtime, relay, receipt, operations, or evaluation validation.

구성 fingerprint는 같은 이름의 다른 구현을 구분하며, skill의 관리 scripts/references/assets도 포함하는 로컬 HMAC임. 내용이 다른 pair들은 같은 구체적 bundle 제안의 근거로 합산하지 말 것. manifest 생성 시각·버전 표기·정렬과 파일 mtime만 달라진 경우는 별도 내용 그룹으로 나누지 말 것. 누락·읽기 실패·symlink·소유 hash 불일치로 확인하지 못한 내용은 unavailable로 남기고 구체 귀속에서 제외할 것. 원문은 저장하지 않으며, 같은 이름의 내용만 변경한 단일 pair에 대한 별도 factor 귀속은 여전히 미지원임.

An interrupted final save can leave both pending and completed receipts. When their identities agree and both are valid, reads prefer the immutable completed receipt. `repair` reports the pending residue, and `repair --quarantine` preserves it separately without modifying the completed bytes. Conflicting identities remain an explicit repair error. View, comparison and proposal commands take one locked observation snapshot per repository and index it by Run ID; the next command reads fresh state.

Repeated verified correctness regressions can support a negative signal even when the primary efficiency measurement improves or ties. Their support uses the independent regression count, with the same minimum pair counts and consistency thresholds; efficiency losses and correctness regressions are not added together to manufacture stronger support. Missing verification, isolated failures and incomplete pairs do not become causal claims.

## Optional held-out generation and task experiment

`test/integration/evaluate_generation_quality.py` starts from a raw project that
has no generated HarnEX installation. It compares a freshly generated harness
with an independent plain copy of that same project. Unlike a topology fixture,
the live generation phase receives only the user's ordinary project brief and
the installed generator instructions. No expected topology or held-out task is
inserted into its generation prompt.

```shell
conda run -n harness python -B test/integration/evaluate_generation_quality.py \
  --project /path/to/raw-held-out-project \
  --brief-file /path/to/project-brief.md \
  --task-file /path/to/held-out-task.txt \
  --verification /path/to/verification-profile.json \
  --dry-run
```

Dry-run is the default and only validates inputs: no clones, model calls,
verification commands, credentials copies or evaluation-state writes occur.
Use `--live --codex-home /path/to/dedicated-auth --repetitions 4 --seed 7` to
explicitly run the experiment. The dedicated Codex home must meet the existing
paired-run clean-home requirements. Only its bounded `auth.json` is copied into
private temporary homes, with directory mode 0700 and file mode 0600. Every
generation/task call has a separate Codex and user home, uses ephemeral native
JSONL capture, ignores user config and rules, and removes copied credentials
after capture. Environment authentication remains inherited as in paired runs.
Use the same explicitly selected official `--codex-binary`, `--model` and
`--reasoning-effort` for all phases. No external advice or generation service is
called by the runner.

Both arms receive the same source bytes and modes, task and user-selected
verification profile. Git metadata and Python/pytest caches are omitted; source
links and special files are refused. Copies have no source Git remote or linked
Git metadata. The source is read and checked again for changes, never reset or
written by the runner. Inputs are bounded to 4096 file/directory entries, 8 MiB
per file and 64 MiB total. Generated copies have an additional 2048-entry/16-MiB
inspection budget for installed and generated files. The original source and
inactive arm are checked after each phase; detected changes exclude that pair.
These checks detect contamination but are not a filesystem security boundary.
Keep the held-out task and verification profile outside
the raw project so generation cannot read them as workspace evidence. The
verification profile uses the existing Schema 1 fields: `schemaVersion`, `id`,
`kind`, `argv` and `timeoutSeconds`. Its explicitly authorized command executes
in the disposable arm; use a self-contained, non-mutating check. Checks that
change copied project content or do not clean up are excluded from success.
External services or absolute paths used by that command are not isolated by
this runner.

There are 1-10 requested pairs. Seeded counterbalancing alternates AB/BA, with
the seed choosing the first order; `--order randomized` is also available.
Generation runs once per pair, without repair loops or retries. Each inference
phase is bounded by `--timeout` (default 900 seconds, maximum 3600), and each
verification by its profile (maximum 300 seconds). The preview reports maximum
native Codex runs and time budgets; these do not bound provider requests or child
inference within a run. Unverified process cleanup stops all remaining runs and
retains skipped pairs in the requested denominator. A generation failure remains in the requested
pair denominator; its treatment task is skipped, while the plain task is still
measured. Valid generation that changes application source before the task is
also counted as failed, preventing generation from pre-solving the experiment.

The JSON report includes every attempt's elapsed time, available token counters,
process/stream status, generation validity, source preservation, verification
result and observed subagent-event count. Generation costs remain separate from
the subsequent task costs, including failed attempts; missing usage is not zero.
`--output NEW_REPORT.json` optionally saves metadata only, outside the source and
authentication directory, after a live run. Existing report files are preserved.
No prompts, final responses, source excerpts or credentials enter that report.

`experimentIdentity` binds each report to hashes of the brief, held-out task,
verification profile, actual generator and management sources, and runner source.
It records the HarnEX version without treating that label as proof of identical
guidance. Compare these identities before combining experiments; hashes do not
retain input text or establish that a task was independently held out.
The runner checks its source identity at generation and task boundaries. An
observed guidance/helper change excludes that pair and stops remaining calls
while preserving the requested denominator; this detects changes rather than
creating a filesystem isolation boundary around the source checkout.

`--evidence-dir NEW_DIRECTORY` explicitly retains generated candidates before
the downstream task, including incomplete drafts from failed generation. The
default retains none. The selected directory must be new and separate from the
source, authentication directory and metadata report; dry-run creates nothing.
Retained files are limited to bounded generated candidate directories and the
managed block of originally configured root instruction files, with private
directory/file modes 0700/0600 on POSIX. An untrusted manifest cannot authorize
copying unrelated source files. Candidates can contain project-derived private
content; preserved user instruction bodies are not copied.
Treat them as private, untrusted evaluation material, not validated output or
enum-only operations evidence. Authentication homes, native transcripts and task
outputs are not copied. Unverified process cleanup skips retention. Retention
failures are reported separately and do not turn failed generation into success.
Use these artifacts for a separately recorded, preferably blinded semantic
review; this option does not perform that review or score quality automatically.

These are descriptive results on user-selected projects and checks. A passing
check, static validity or observed subagent event does not establish domain
correctness, successful native skill discovery, general task benefit,
or a causal cost reduction. `semanticBenefit` remains `not-measured`; the runner
does not modify the installed product, propose a topology change or silently
promote these reports into concrete-attribution evidence.
