import test from "node:test";
import assert from "node:assert/strict";
import { workerActionAllowed, prepareWorkerChange, isCurrentWorkerChange } from "./workers.ts";
import type { Worker, WorkerSnapshot } from "./workers.ts";

const running: Worker = {role: "cognition", configured: true, enabled: true,
  revision: "9007199254740993", state: "RUNNING", process_alive: true,
  last_drain_timed_out: false, drain_remaining_seconds: null, retry_after_seconds: null,
  recent_start_attempts: 1};
const snapshot: WorkerSnapshot = {epoch: "owner-one", workers: [running]};

test("only startup-configured roles and eligible states permit control", () => {
  assert.equal(workerActionAllowed(running, "restart"), true);
  assert.equal(workerActionAllowed(running, "disable"), true);
  assert.equal(workerActionAllowed(running, "enable"), false);
  assert.equal(workerActionAllowed({...running, configured: false, state: "NOT_CONFIGURED"}, "enable"), false);
  assert.equal(prepareWorkerChange(snapshot, "unregistered", "restart"), null);
  for (const state of ["DRAINING", "RESTART_PENDING", "DRAIN_TIMEOUT", "SUPERVISOR_DRAINING"] as const) {
    for (const action of ["enable", "disable", "restart"] as const) {
      assert.equal(workerActionAllowed({...running, state}, action), false);
    }
  }
  assert.equal(workerActionAllowed({...running, enabled: false, state: "DISABLED", process_alive: false}, "enable"), true);
  assert.equal(workerActionAllowed({...running, state: "RESTART_LIMIT", process_alive: false}, "restart"), false);
});

test("confirmation is bound to the exact supervisor and role revision without JS precision loss", () => {
  const change = prepareWorkerChange(snapshot, running.role, "restart");
  assert.ok(change);
  assert.equal(change.expected_revision, "9007199254740993");
  assert.equal(isCurrentWorkerChange(snapshot, change), true);
  assert.equal(isCurrentWorkerChange({...snapshot, epoch: "owner-two"}, change), false);
  assert.equal(isCurrentWorkerChange({...snapshot, workers: [{...running, revision: "9007199254740994"}]}, change), false);
  assert.equal(isCurrentWorkerChange({...snapshot, workers: [{...running, process_alive: false, state: "BACKOFF"}]}, change), false);
  assert.equal(isCurrentWorkerChange(null, change), false);
});
