# P3.5-F7a — Target-host deployment and performance validation

**Status: executable candidate; target-host evidence NOT RUN; formal exit OPEN/BLOCKED.** This is an operator-run acceptance increment, not a production feature, cloud waiver, new scheduler or relaxation of E1–E7. Reviewed merged base `4caee746b300936176c40c1022aeb04344945468`; [F7 ledger](p35-f7-consolidated-acceptance.md) and [exit criteria](phase3-5-plan.md#exit-criteria) remain controlling.

## 1. Verified F7 baseline

PR [#271](https://github.com/BetrayedByEthanol/Chatbot/pull/271) merged; reviewed head `feb6260ac0fbabd950df63ac4586097afa89a117`. [Phase 0 run 48749784396](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48749784396) passed (4,258 PostgreSQL tests, 16 skipped, one warning; separately 1,744 driver-free tests, 624 skipped, one warning; native GUI smoke passed). [Phase 1 run 48749784279](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48749784279) passed; F7 actual launcher and worker recovery test passed in 26.27 seconds including setup.

Inspected downloaded [artifact 16503092976](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48749784279/artifacts/16503092976), ZIP SHA256 `87c909c1b30bc37ffdc3b7878a2ce0bdcb246b361253901561454c6cef6a52e3`, JSON and JUnit (1 test, 0 failures/errors/skips). Report checkout was synthetic PR merge SHA `0293bd32c184c506bf5e693a7d24d5711cd331c1`, candidate head matched. All nine integrated checks passed; no bearer, raw messages or DSN in JSON. CI host x86_64, 4 logical CPUs, qwen2.5:0.5b, two paired samples:

| Metric | Minimal | Collected |
|---|---:|---:|
| Response p50 ms | 724.38 | 658.49 |
| Response p95 ms | 761.29 | 802.34 |
| Output-ready p95 ms | 724.27 | 759.42 |
| Supervisor RSS p95 MiB | 66.00 | 66.23 |
| Paired response delta p95 ms | — | +41.05 |

This is historical CI evidence, not target-host acceptance or a threshold. Artifact expiration is 18 December 2026; record the digest and bounded results here rather than commit private raw artifacts. Current F7a candidate CI and target run are separate.

## 2. Bounded executable protocol

[`scripts/p35_f7a_target_host.py`](../scripts/p35_f7a_target_host.py) combines the already-reviewed [real launcher scenario](../tests/test_p35_f7_live_deployment.py) and [real-model contention scenario](../tests/test_p2f34_performance_contention.py) in sequence using separate new disposable databases. No fake provider substitution or automatic fallback, cloud call, production database or service reset. Existing integration tests remain controlling. F7a adds no migration or runtime module.

The [protocol template](p35-f7a-protocol-template.json) is deliberately incomplete and rejected until filled and explicitly approved. The protocol binds exact Git checkout, stable hardware configuration fingerprint (CPU model, memory, CPU affinity count, available NVIDIA inventory; not machine attestation), exact installed model name/digest, sample count, minimum observed overlap/real Cognitive commits, device mode, and all applicable numeric limits. The operator reviews the full protocol and supplies its exact byte SHA256 before execution; a changed protocol requires new approval. No default SLA derived from CI or assumed hardware.

Use **20 pairs in each harness**: a bounded initial sample (nearest-rank p95 is the 19th ordered value), not statistical precision or a universal SLA. This is a proposed test-design decision, not an operator-approved threshold. Counterbalanced AB/BA ordering, fresh conversations, same model digest. F7 starts/stops the actual application for each arm; the model has been exercised earlier in the scenario, but provider residency, cache and load are not forced. P2-F3.4 warmup/approach and contention observations use its existing actual Ollama adapter and leased Cognitive work across separate scopes; it uses rendezvous to arrange overlapping HTTP intervals. It is not proof of registered priority-capacity protection under simultaneous P0/P1/P2 or parallel device compute. Keep actual compute and owner commit separate. For initial representative coverage, consider requiring at least 18 overlapping pairs out of 20; select minimum successful cognitive commits explicitly for the intended model/quality requirement. These are suggestions, not silently accepted values.

| Protocol limit | Exact measured meaning |
|---|---|
| response_p50_ms, response_p95_ms | Worse arm percentile of end-to-end authenticated socket response (minimal logging vs collected diagnostics). |
| output_ready_p95_ms | Worse arm persisted output-ready latency percentile; missing samples block. |
| diagnostic_delta_p95_ms | Paired collected minus minimal response wall time; includes observed model variability, not pure instrumentation cost. |
| loaded_response_p95_ms | P2-F3.4 response wall time on completed foreground pairs with positive actual HTTP overlap; includes rendezvous. |
| contention_delta_p95_ms | Loaded minus idle foreground response time for those same matched pairs. |
| cognitive_schedule_to_claim_p95_ms | Existing operation schedule-to-claim elapsed time including schedule/claim transactions; **not** provider/model queue wait. |
| runtime_tree_peak_rss_mib | Largest sampled sum of RSS of F7 supervisor and descendant processes while measuring a response, nominal 100ms delay. Includes text worker; shared pages may be double-counted, not PSS or exact peak. Requires both supervisor/worker throughout successful samples and no read errors. |
| host_ram_used_peak_mib | Largest sampled system MemTotal minus MemAvailable over both runs; includes other processes, DB, provider, OS/cache effects; not attribution. |
| device_memory_used_peak_mib | NVIDIA only: max sampled global used MiB of any observed NVIDIA device across both runs. Also records max utilization, not per-request/device attribution. CPU_ONLY declaration requires null device limit; not proof of CPU placement. |

Missing/invalid numeric evidence is BLOCKED, exceeded approved limit FAIL. Invalid provenance, incomplete sample counts, insufficient overlapping pairs, owner commit counts, or failed test return codes cannot produce PASS. All foreground contention pairs must complete; no excluding slow or failed foreground pairs to improve p95. No automatic retries that inflate results. Negative paired deltas are legitimate observations, not guaranteed improvements. Host memory samples use nominal one-second delay between reads; NVIDIA commands can lengthen the interval. Report min/max process counts and sample read errors; short-lived allocations may be missed. If target uses AMD/Intel GPU or other device telemetry, this initial NVIDIA/CPU-only implementation cannot measure it; do not label it CPU-only just to pass.

## 3. Run on the actual target host

Requirements: Linux graphical host for manual desktop review, Python >=3.11, local PostgreSQL (existing supported migrations), loopback Ollama with the intended exact installed model tag, Git and optional nvidia-smi for NVIDIA. Use an isolated test deployment, no private user DB or production workloads. Do not copy user data or secrets to the repository. Do not unload or stop an unrelated provider. Reserve the intended hardware for the run and record workload conditions, power mode, provider settings, process placement/cgroup restrictions and CPU/GPU model selection separately. No assumptions about the user's hardware.

From the reviewed checkout (after F7a merge):

```sh
python -m pip install -e '.[test]'
mkdir -p "$HOME/private-evidence"
chmod 700 "$HOME/private-evidence"
# Replace with the exact installed tag reported by Ollama.
python scripts/p35_f7a_target_host.py inventory --model YOUR_MODEL:TAG \
  > "$HOME/private-evidence/f7a-inventory.json"
cp docs/p35-f7a-protocol-template.json "$HOME/private-evidence/f7a-protocol.json"
```

Open the inventory and fill `checkout_sha`, `hardware_sha256`, `model` (exact tag), `model_digest` and applicable limits in the private protocol JSON. CPU-only or NVIDIA is an operator declaration, not automatic detection of where the model ran. Review the limits before measuring:

```sh
python scripts/p35_f7a_target_host.py validate-protocol \
  "$HOME/private-evidence/f7a-protocol.json"
```

The command prints the validated complete protocol and approval SHA256. Decide that the actual hardware/model and workload are representative and approve this exact digest; do not derive it automatically after a measurement or choose thresholds retroactively. If hardware/model is changed, obtain a new inventory and approval.

Using your local trusted PostgreSQL operator, create **two new empty databases** (for example `phase35_f7_deploy_run1` and `phase35_f7a_contention_run1`). The runner will not create or drop databases. Both must be empty (default public schema, no user objects/custom extension), on explicit loopback IP or local Unix socket with a single port. Do not use any existing persona database or run two acceptance processes on the same DB. The runner validates both before starting migrations and holds cooperative per-DB advisory locks until completion; these are not an exclusive database-server lock against unrelated tools. Clear ambient libpq PG* variables (including service/hostaddr overrides); supply the exact two local DSNs privately, for example with masked bash input:

```sh
read -rsp 'Deployment DSN: ' P35_F7A_DEPLOY_DB; echo
read -rsp 'Contention DSN: ' P35_F7A_CONTENTION_DB; echo
export P35_F7A_DEPLOY_DB P35_F7A_CONTENTION_DB
python scripts/p35_f7a_target_host.py run \
  --protocol "$HOME/private-evidence/f7a-protocol.json" \
  --approve-sha256 APPROVED_PROTOCOL_SHA256 \
  --out-dir "$HOME/private-evidence/f7a-run1"
unset P35_F7A_DEPLOY_DB P35_F7A_CONTENTION_DB
```

DSN example structure (do not enter a real secret into command history): `host=/var/run/postgresql port=5432 dbname=phase35_f7_deploy_run1 user=YOUR_TEST_OPERATOR`. Use the separate contention database name for the second DSN. For TCP specify explicit `host=127.0.0.1` or `host=::1`; do not rely on ambient PG settings. Never use a production DB. Both subprocesses use the installed package and exact clean checkout, scrub prior Persona/registry credentials and test overrides, and restrict local model endpoint. A bounded private output directory must not already exist and must be outside the repository. No hosted-CI run can be marked target-host by this runner. A new approved protocol is required if checkout/hardware/model changes.

The process runs real inference for the F7 deployment samples and P2-F3.4 approach/contention pairs. Slow local models may need substantial time; existing bounded provider timeout and workload contracts are not changed. Synthetic deployment fixture credentials in sampled mode have a bounded 24-hour lifetime via the existing trusted issuance owner; no real user credential is extended. Do not force-kill unrelated processes. If interrupted or a cleanup fails, the evidence is incomplete; inspect ownership with the existing launcher, confirm the disposable runtime is stopped, and do not reuse either database. Direct diagnostic reruns require a *new* isolated DB and private log handling. The runner suppresses raw pytest output to avoid copying connection details into acceptance artifacts; it reports stage/returncodes and any completed bounded raw evidence, not a raw exception.

## 4. Review the resulting evidence

Output directory contains:

- `approved-protocol.json` — exact approved bytes, SHA256 recorded in final report.
- `deployment.json` — F7 owner, persistence, recovery, lifecycle, diagnostics and paired response samples; real runtime+text-worker tree RSS in target mode.
- `contention.json` — actual P2-F3.4 model, approach and contention intervals, completions, exclusions and cognitive outcomes.
- `target-report.json` — actual before/after checkout/model/hardware inventory, sample counts/limits/recomputed verdicts, PostgreSQL versions and host/device sampled memory. May contain an incomplete stage on failure.

Exit 0 = bounded metrics PASS, 1 = FAIL, 2 = BLOCKED/preflight error. **Even PASS does not set full_phase_acceptance.** Review the raw sample/overlap/commit denominators, actual hardware and configuration; check exact protocol digest. Share only inspected sanitized reports if needed, not DSNs, private logs, bearer tokens or database dumps. Delete/dispose only the explicitly named synthetic databases after operator review. No database or provider automatic shutdown/drop beyond the existing F7 isolated runtime stop.

### Manual deployment review (separate synthetic deployment)

Use the [local launcher](p35-f6a-local-runtime-launcher.md), [administration UI](p35-f6b-local-administration-ui.md) and [lifecycle controls](p35-f6c-authenticated-lifecycle.md) with a separately provisioned synthetic persona, normal intended worker/model/budget configuration and existing trusted issuance. Do not repurpose the two benchmark DBs (their state and budgets deliberately change). Record PASS/FAIL/BLOCKED for each: doctor/start/status; chat response/ACK and reconnect; native admin display and scoped metadata/private consent; goal/configuration exact preview and receipt; departure/return/switch and successor credential; closing admin and chat leaves service alive; safe stop/restart preserves state; expected worker roles show progress via owner operations, not just process liveness. Keep screenshots/credentials private. If any setup/provisioning or actual role is missing, record the gap rather than claim manual acceptance.

## 5. Residuals and decisions

This supplies a reproducible operator workflow and checks bounded latency, diagnostic delta, actual overlapping HTTP workload and real committed cognition, sampled supervisor+text-worker RSS and whole-host RAM/NVIDIA memory. It does **not** yet supply a full tracing-disabled vs enabled measurement (durable traces are still present in both arms), actual provider/model queue timestamps, peak PSS or per-device/per-request physical attribution, all-core-worker registered P0/P1/P2 physical contention, manual deployment approval, or target results. The P2-F3.4 real adapter experiment and F4 priority/reservation regression evidence remain separate. E5 remains BLOCKED until the target measurement protocol and remaining requirements are explicitly satisfied or a reviewed architectural decision changes them. E6 manual target deployment remains open; E4 cloud and F5 administrative residuals remain independent. No threshold/waiver chosen here, no full acceptance or Phase 4 expansion. Candidate tests and modified live smoke await exact-head CI. Local environment lacks actual target host, Psycopg/PostgreSQL and Ollama; no target inference or measurements performed. Rollback removes only evidence/test/CI files; no schema or production code changes.
