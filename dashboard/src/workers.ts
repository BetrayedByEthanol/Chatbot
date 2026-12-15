// Runtime-local worker settings, not execution permissions or task controls.
export type WorkerAction = "enable" | "disable" | "restart";
export type WorkerState = "RUNNING" | "WAITING" | "BACKOFF" | "RESTART_LIMIT" |
  "SPAWN_FAILED" | "DRAINING" | "RESTART_PENDING" | "DRAIN_TIMEOUT" |
  "DISABLED" | "NOT_CONFIGURED" | "SUPERVISOR_DRAINING";
export type Worker = {
  role: string; configured: boolean; enabled: boolean; revision: string;
  state: WorkerState; process_alive: boolean; last_drain_timed_out: boolean;
  drain_remaining_seconds: number | null; retry_after_seconds: number | null;
  recent_start_attempts: number;
};
export type WorkerSnapshot = {epoch: string; workers: Worker[]};
export type WorkerChange = {
  action: WorkerAction; role: string; expected_epoch: string; expected_revision: string;
};
export function workerActionAllowed(row: Worker, action: WorkerAction): boolean {
  if (!row.configured || ["NOT_CONFIGURED", "DRAINING", "RESTART_PENDING", "DRAIN_TIMEOUT",
    "SUPERVISOR_DRAINING"].includes(row.state)) return false;
  switch (action) {
    case "enable": return !row.enabled && !row.process_alive && row.state === "DISABLED";
    case "disable": return row.enabled;
    case "restart": return row.enabled && row.process_alive && row.state === "RUNNING";
  }
}
export function prepareWorkerChange(snapshot: WorkerSnapshot, role: string, action: WorkerAction): WorkerChange | null {
  const row = snapshot.workers.find(worker => worker.role === role);
  if (!row || !workerActionAllowed(row, action)) return null;
  return {action, role, expected_epoch: snapshot.epoch, expected_revision: row.revision};
}
export function isCurrentWorkerChange(snapshot: WorkerSnapshot | null | undefined, change: WorkerChange): boolean {
  if (!snapshot || snapshot.epoch !== change.expected_epoch) return false;
  const row = snapshot.workers.find(worker => worker.role === change.role);
  return !!row && row.revision === change.expected_revision && workerActionAllowed(row, change.action);
}
