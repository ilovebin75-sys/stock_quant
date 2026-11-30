# QQQM V162 — read-only restart integration audit

Adds `restart_integration_v162.py` to cross-check initial broker order, journal intents, and optional durable cumulative checkpoints. `--live-check` intentionally passes no checkpoint path, so it **never creates or modifies** the checkpoint database. A matching synthetic checkpoint does **not** certify real broker restart recovery. All live order transmission remains disabled. Existing initial-only gate remains active.

Run:
```bash
cd ~/stock_quant
unzip -o ~/Downloads/qqqm_live_v162.zip -d .
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/qqqm.py --live-check
```

Look for `restart_integration_v162`. Real ACK, partial fills, fresh quote, settled cash, and LOC acceptance remain unverified. Do not authorize live orders based on this audit.

## V163 — 읽기 전용 체크포인트 경로/무결성 진단
- `checkpoint_diagnostics_v163`는 주문 의도 장부 및 별도 체크포인트 후보 파일의 존재, SQLite quick_check, 필수 테이블/컬럼, 행 수를 **읽기 전용**으로 점검합니다.
- 후보 경로: `~/stock_quant/qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3`. 파일이 없어도 생성하지 않습니다. 기존 실계좌 전략 장부를 수정하지 않습니다.
- 체크포인트 파일이 없다는 것은 현재 상태에서 정상일 수 있으며, **복구 인증 성공을 의미하지 않습니다**.
- 이 점검은 주문 ACK 인증, 실제 부분체결, 실계좌 재시작 복구, 결제자금, 최신 호가, LOC 접수 검증을 대신하지 않습니다. 주문 전송은 비활성화 상태입니다.

## V164 — 격리된 최초 주문 체크포인트 초기화/재시작 리허설
- `bootstrap_rehearsal_v164`: V160의 검증된 최초 주문 1주/$276.73 및 V163의 읽기 전용 장부 진단이 정상이고, 실제 체크포인트 파일이 **없는 경우에만** 리허설합니다.
- OS 임시 디렉터리에만 SQLite DB를 생성하고, 최초 주문 체크포인트 기록 → 별도 연결 재조회 → 동일 스냅샷 중복 반영 방지 → 충돌 스냅샷 거부 및 롤백 → 임시 DB 삭제를 점검합니다.
- 실제 전략 장부, 주문 의도 장부, 실계좌 체크포인트를 쓰지 않습니다. 실주문 API를 호출하지 않습니다.
- 실계좌 체크포인트가 이미 존재하거나 기존 주문 장부가 비어 있지 않으면 임의로 덮어쓰지 않고 fail-closed 중단합니다.
- `--live-check` 결과의 `bootstrap_rehearsal_v164`를 확인하세요. 임시 DB 리허설 성공은 **실제 재시작/부분체결 복구 인증이 아닙니다**.

## V165: read-only checkpoint initialization preflight

`bootstrap_preflight_v165` cross-checks the existing one-share historical order,
strategy ledger, empty intent journal, V163 SQLite diagnostics and V164 isolated
rehearsal. A mismatch fails closed. This audit never initializes the real
checkpoint, never writes to the strategy ledger or order journal, and never
submits orders. A passing result is **not** permission to initialize the real
checkpoint or enable live trading. Broker ACK, real partial fills, settlement,
fresh executable quotes and LOC cutoff remain unverified.

## V166: read-only backup readiness inspection

`backup_readiness_v166` inspects the existing strategy ledger and durable intent
journal using read-only SQLite integrity and schema checks. It verifies the
historical initial position, empty order journals, absence of a real checkpoint,
backup path collision risks, and estimated free disk space. It does **not** create
a backup directory, backup file, or checkpoint. The backup location is reserved
conceptually as `~/stock_quant/qqqm_live_integration/backups/pre_bootstrap_v166`;
no file is written there by `--live-check`. If V166 blocks, do not force
initialization; investigate the reported `BACKUP_READINESS_V166_*` reason.

Passing V166 is **not** a verified recoverable backup or authorization for live
trading. A future separately approved backup must be safely captured and
restored/tested before any actual checkpoint bootstrap. Existing holdings remain
protected and broker orders remain disabled.

## V167 — WAL-aware explicit online backup and isolated restore test

V166's earlier immutable read-only inspection rejected existing SQLite WAL/SHM files.
V167's `--live-check` **does not** create backups. It reports `online_backup_v167` and
recognizes that sidecars require the SQLite Online Backup API, not deletion.

Only after explicit approval, run:

```bash
cd ~/stock_quant
mkdir -p qqqm_live_integration/backups
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/online_backup_v167.py --create-backup-v167
```

The script reads both original SQLite databases using `mode=ro` and SQLite's online
backup API, writes unique files under `qqqm_live_integration/backups/`, validates
schema/integrity and the initial 1 QQQM share at $276.73, and tests each backup
through a separate temporary restored SQLite database. It never deletes WAL/SHM,
modifies original strategy tables, initializes the real checkpoint, or submits
broker orders. The source SQLite engine may create/update shared-memory coordination
metadata while accessing WAL; this is not a guarantee of byte-for-byte unchanged
sidecars. If another process changes the original database between the two
independent backups, cross-database atomicity is **not** guaranteed. Quiesce
writers before running, and review backup report before any checkpoint work.

Passing backup verification is NOT permission for live trading.

## V168: read-only prebootstrap verification (separate command)

V167 backup success alone is not authority to initialize a checkpoint or send broker orders.
V168 rechecks the V167 report, SHA-256 and byte counts of both backups, SQLite
quick_check, required schema, original QQQM 1 share at $276.73, empty journals,
current sources against backed-up logical contents, and absence of real checkpoint.
No backup, checkpoint, journal, ledger or broker writes. Source SQLite may use WAL;
read-only SQLite connections read committed WAL frames. Backup directory must be an
immediate child of `qqqm_live_integration/backups` named `pre_bootstrap_v167_*`.

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B \
  qqqm_live_integration/prebootstrap_verify_v168.py \
  --verify-prebootstrap-v168 \
  --backup-dir ~/stock_quant/qqqm_live_integration/backups/pre_bootstrap_v167_20261110T195053047230Z
```

This standalone check intentionally bypasses V166's outdated live-check WAL-sidecar
precondition. `qqqm.py --live-check` may still report V166's sidecar block; do not
interpret that as V168 failure. No order transport is connected. Do not delete WAL/SHM.

## V169: verified-backup isolated checkpoint rehearsal (no real checkpoint write)

Run after V168 has passed:

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B \
  qqqm_live_integration/checkpoint_rehearsal_v169.py \
  --rehearse-checkpoint-v169 \
  --backup-dir ~/stock_quant/qqqm_live_integration/backups/pre_bootstrap_v167_20261110T195053047230Z
```

V169 re-runs V168 against the existing backup and current SQLite state, then exercises the V164 atomic checkpoint engine **only in a disposable temporary SQLite database**. It verifies initial order 000042873, qty 1, notional $276.73, restart idempotence, and conflict rollback. The historical order inputs to the isolated test are fixed fixtures after V168 ledger/backup validation, **not a fresh broker fill authentication**. V169 never initializes a real checkpoint, sends orders, or authorizes live trading. Existing V166 live-check WAL sidecar block may remain; this is a separate CLI.

## V170: EXPLICITLY APPROVED initial checkpoint initialization (writes ONLY checkpoint)

**Warning:** This step creates one persistent SQLite checkpoint file. It is NOT
an order, does not enable orders, and does not verify live ACK, partial fills,
settled cash, executable quotes or LOC acceptance. Keep existing backups.
Run only if the strategy ledger and intent journal have not changed since V168.

```bash
cd ~/stock_quant
unzip -o ~/Downloads/qqqm_live_v170.zip -d .
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B \
  qqqm_live_integration/checkpoint_initialize_v170.py \
  --initialize-checkpoint-v170 \
  --confirm INITIALIZE_QQQM_INITIAL_CHECKPOINT_ONLY \
  --backup-dir ~/stock_quant/qqqm_live_integration/backups/pre_bootstrap_v167_20261110T195053047230Z
```

V170 rechecks V168 verified backups and current sources, builds an isolated
staged SQLite DB using the V161 engine, verifies one QQQM initial fill
(order 000042873, 1 share, $276.73), rechecks source snapshots, and publishes
using an atomic no-clobber hard link. An existing checkpoint is never
replaced or reset. Concurrent changes to strategy ledger or intent journal
must be prevented by stopping any other program that writes them before
running this one-time initialization. Two-source consistency is not a
transactional snapshot across both DBs. Do not delete WAL/SHM files.

Expected success status: `V170_REAL_INITIAL_CHECKPOINT_CREATED_VERIFIED`.
If it fails, do not retry blindly; preserve all files and share the output.
`qqqm.py --live-check` may still block on V166 sidecars; do not use it to
infer this checkpoint failed. V170 does NOT enable or send broker orders.

## V171: read-only order transport discovery after V170

V170 has already created the real initial checkpoint. **Never rerun V170 initialization.**
V171 validates the existing checkpoint via SQLite `mode=ro` and runs only
`kiwoomcli --help` to discover the CLI surface. It **does not invoke an order
subcommand**, submit orders, or enable trading. `--help` is not evidence of
broker ACK or live order-type support. V166 sidecar-based `qqqm.py --live-check`
may still block; use the separate V171 command below.

```bash
cd ~/stock_quant
unzip -o ~/Downloads/qqqm_live_v171.zip -d .
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B \
  qqqm_live_integration/order_transport_audit_v171.py \
  --audit-order-transport-v171
```

Expected status if checkpoint and CLI help can be inspected:
`V171_CHECKPOINT_AND_CLI_SURFACE_READ_ONLY_VERIFIED`. This **does not** mean
live orders are ready: authenticated broker ACK, execution-level partial fills,
settled cash, fresh executable quotes, LOC acceptance and fail-closed durable
intent-to-ACK recovery remain unverified. All order permission fields remain false.

## V172 — offline QQQM order protocol validation

`order_protocol_v172.py` validates A LOC and B limit request structures, stable
SHA-256 intent keys, and an illustrative ACK response shape. The ACK example is
**synthetic**, not observed from the broker. No CLI order commands, `--confirm`,
network transport, journal/ledger/checkpoint writes, or live trading are performed.
The stable key alone is not a durable duplicate-prevention mechanism; actual
broker ACK authentication, durable state transitions, and execution-level fill
reconciliation remain unimplemented. The A reference price is an example only.

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B \
  qqqm_live_integration/order_protocol_v172.py --audit-order-protocol-v172
```

Do not run old V165-V169 initial-checkpoint preflight or V170 initialization
again now that the actual V170 checkpoint exists. Keep live orders disabled.
