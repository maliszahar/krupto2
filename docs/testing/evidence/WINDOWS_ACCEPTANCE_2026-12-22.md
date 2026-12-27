# Windows source-build acceptance evidence — 2026-12-22

**Scope:** source build 0.1.14 only. This evidence does not verify an installer, signed release, userData ACL/persistence/backup, repeated-restart exhaustion, soak/performance, or Binance live behavior.

**Artifact used for the two successful crash-recovery runs:** `krupto2-source-0.1.14-crash-recovery.zip`, SHA-256 `a32f8c942682363c13a6b23b0c19b63f0eb17a141ebbc6c30e057bcde4e34e97`.

## Run 1 — JSON report

User-provided report: `krupto2-windows-acceptance-20261222-215205.json`.

- Windows `10.0.26300.0`, Node `v22.24.0`; setup's npm audit reported 0 vulnerabilities.
- Overall `PASS`; exit code 0.
- App window opened; one harness-owned Uvicorn child was confirmed (PID `16904`). The controlled crash probe targeted that revalidated child only; Main launched replacement PID `12016` and authenticated readiness passed.
- Second Main was denied by the single-instance lock; no second window/backend appeared.
- Both recorded backend PIDs and both dev launch roots exited during graceful cleanup.

## Run 2 — console report

User-provided console output; harness reported log path `krupto2-windows-acceptance-20261222-215725.json` (the JSON file itself was not attached).

- Overall `PASS`; exit code 0.
- App window opened; one harness-owned Uvicorn child (PID `2028`) was controlled-crash tested; replacement PID `10024` passed authenticated readiness.
- Single-instance rejection and cleanup of backend children/dev roots passed.

## Safety and interpretation

The acceptance harness injected a crash only into the Uvicorn PID recorded from its fresh startup log and revalidated against process creation time, command line, and test-owned descendant tree. It did not target unknown PIDs or legacy port `8765`. The two runs are evidence for one controlled backend restart in this source build, not general production recovery or recovery of wallet/trading state.
