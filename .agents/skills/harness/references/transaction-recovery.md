# Transaction Recovery

Read this reference when status or apply reports `.harness/transaction.json`.

## Lifecycle

1. Harness revalidates every managed hash, full target hash, and create-path absence.
2. 스테이징과 백업 전에 공유 프로젝트의 저널 경로를 배타적으로 생성하고 `preparing` 상태를 기록할 것. 다른 작업의 저널이 이미 있으면 중단할 것.
3. It writes desired outputs under `.harness/transactions/<id>/staged/`, copies update targets under `backups/`, records original and desired permission modes, and marks the journal `prepared`.
4. It replaces create and update targets with their desired modes, recording progress after each replacement.
5. It replaces `.harness/manifest.json` last, marks the transaction `committed`, and removes the journal workspace.

An ordinary write error triggers rollback in the same process. A process termination, machine restart, or cleanup failure may leave the journal for the next run.

`preparing`과 `prepared`는 대상 변경 전 상태임. `prepared`에서 원래 없던 파일이 나타나거나 대상이 바뀌면 예정한 내용과 일치해도 소유권을 추정하거나 삭제하지 말 것. 작성 중단으로 저널이 불완전하면 보존하고 수동 검토할 것.

## Recovery

Run:

```shell
harnex helper harness_apply --root <repo-root> --recover
```

Recovery does not trust only the recorded applied-path list. It checks every operation against the original and desired hashes, so it also handles a termination after target replacement but before the progress marker was written.

- An unchanged original is left in place.
- A transaction-created file matching the staged hash is removed.
- An updated target matching the staged hash and mode is restored from its verified backup with the original mode.
- A missing updated target is treated as an external deletion and preserved as a recovery conflict.
- A target with any other hash is treated as an external edit and is preserved.

Recovery validates all content hashes and portable permission modes before restoring or removing any target. If one target already conflicts, no recovery mutation begins and the journal remains available for inspection. It also rechecks each target immediately before restoring or removing it. A change detected during recovery stops further mutation and preserves the journal; earlier targets may already have been restored. Ownership, ACLs, and timestamps remain platform-managed and are outside transaction schema 2.

Inspect the current state without mutation:

```shell
harnex helper harness_apply --root <repo-root> --inspect-transaction
```

## Orphaned staging workspace

If `.harness/transactions/` exists without `.harness/transaction.json`, normal hash-based recovery is impossible because no journal identifies intended targets. Inspect first. If the output confirms `orphaned-workspace` and the contents are disposable staging data, remove only that reserved workspace with:

```shell
harnex helper harness_apply --root <repo-root> --clean-orphaned-transaction
```

This command refuses to run when a journal exists and does not modify generated target files.

## Manual conflict handling

Do not delete the journal or transaction directory to bypass a conflict. Preserve the external edit separately, then restore the conflicted target to either the recorded original content or the staged transaction content. Run `--recover` again and confirm that status reports no transaction before generating another plan.
