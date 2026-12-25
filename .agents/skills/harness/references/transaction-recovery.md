# Transaction Recovery

Read this reference when status or apply reports `.harness/transaction.json`.

## Lifecycle

1. Harness revalidates every managed hash, full target hash, and create-path absence.
2. 스테이징과 백업 전에 공유 프로젝트의 저널 경로를 배타적으로 생성하고 `preparing` 상태를 기록할 것. 다른 작업의 저널이 이미 있으면 중단할 것.
3. It writes desired outputs under `.harness/transactions/<id>/staged/`, copies update targets under `backups/`, records original and desired permission modes, and marks the journal `prepared`.
4. 새 파일을 게시하기 전에 해당 파일의 식별 정보를 기록하고, 실제로 반영한 순서대로 적용 목록을 갱신할 것.
5. `.harness/manifest.json`을 마지막에 기록하고 생성 근거, 활성 지침, 유지한 파일과 기록한 결과를 다시 검증할 것. 변경이 감지되면 외부 편집은 보존하고 해당 트랜잭션이 작성한 결과만 되돌릴 것. 검증에 성공하면 `committed`로 표시하고 저널 작업 공간을 정리할 것.

An ordinary write error triggers rollback in the same process. A process termination, machine restart, or cleanup failure may leave the journal for the next run.

`preparing`과 `prepared`는 대상 변경 전 상태임. `prepared`에서 원래 없던 파일이 나타나거나 대상이 바뀌면 예정한 내용과 일치해도 소유권을 추정하거나 삭제하지 말 것. 작성 중단으로 저널이 불완전하면 보존하고 수동 검토할 것.

## Recovery

Run:

```shell
harnex helper harness_apply --root <repo-root> --recover
```

적용 목록은 계획한 순서의 연속된 앞부분이어야 함. 완료 상태에서는 전체 목록을 요구할 것. 새 저널은 적용 직전 파일 식별 정보까지 대조할 것. 기록된 대상과 쓰기 진행 중인 한 건을 넘어 후속 계획 항목까지 되돌리지 말 것. 이전 형식에서 쓰기 주체를 확인할 수 없는 진행 중 항목은 보존하고 수동으로 검토할 것.

- An unchanged original is left in place.
- 트랜잭션이 생성한 것으로 확인되고 저장된 내용과 권한이 일치하는 파일만 제거할 것.
- An updated target matching the staged hash and mode is restored from its verified backup with the original mode.
- A missing updated target is treated as an external deletion and preserved as a recovery conflict.
- A target with any other hash is treated as an external edit and is preserved.

Recovery validates all content hashes and portable permission modes before restoring or removing any target. If one target already conflicts, no recovery mutation begins and the journal remains available for inspection. It also rechecks each target immediately before restoring or removing it. A change detected during recovery stops further mutation and preserves the journal; earlier targets may already have been restored. Ownership, ACLs, and timestamps remain platform-managed and are outside transaction schema 2.

Inspect the current state without mutation:

```shell
harnex helper harness_apply --root <repo-root> --inspect-transaction
```

## Orphaned staging workspace

`.harness/transaction.json` 없이 `.harness/transactions/`만 남으면 대상 소유권을 확인할 수 없음. 먼저 `--inspect-transaction`을 실행할 것. `orphaned-workspace` 상태에서 아래 명령으로 빈 디렉터리만 정리할 것. 파일이 남아 있으면 별도로 보존하고 내용을 확인할 것.

```shell
harnex helper harness_apply --root <repo-root> --clean-orphaned-transaction
```

This command refuses to run when a journal exists and does not modify generated target files.

## Manual conflict handling

적용 전에 원본 파일이 사라지거나 내용 또는 권한이 변경되면 자동 정리를 중단하고 `.harness/transaction.json`과 `.harness/transactions/<id>/backups/`를 보존할 것. 원본과 외부 변경을 별도로 확보한 뒤 복구할 파일을 사용자와 확인할 것. 저널에 기록된 원본과 권한을 복원한 뒤 `--recover`를 실행할 것.

충돌을 우회하기 위해 저널이나 백업을 삭제하지 말 것. 외부 수정본과 복구 자료를 별도 보존할 것. 새 파일 생성에는 Linux 하드 링크 또는 Windows의 덮어쓰기 없는 이동을 사용함. 기존 파일 갱신에는 Linux의 원자적 파일 교환 또는 Windows의 `ReplaceFileW`가 필요함. 공유 파일시스템이 이를 지원하지 않으면 강제로 덮어쓰지 말 것. 원본과 현재 상태를 검토한 뒤 복구하고, 새 계획을 생성하기 전에 보류 중인 트랜잭션이 없는지 확인할 것.
