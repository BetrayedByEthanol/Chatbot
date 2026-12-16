// The cursor is a decimal string, never a JS number: owner sequences are bigint.
export const MAX_ROWS = 256;
export const MAX_CURSOR = 9223372036854775807n;
export type DiagnosticRow = {
  collection_sequence: string;
  record_id: string;
  trace_id: string;
  recorded_at: string;
  severity: number;
  domain: string;
  code: string;
  outcome: string;
  reason: string;
  turn_id: string | null;
  operation_id: string | null;
  duration_ms: number | null;
};
export type Frame = {
  type: "diagnostics";
  instance_id: string;
  records: DiagnosticRow[];
  next_after: string;
  high_watermark: string;
  has_more: boolean;
  unavailable_collected: string;
};
export type Feed = {
  rows: DiagnosticRow[];
  after: string;
  watermark: string;
  unavailable: bigint;
  displayDropped: bigint;
};
export const initialFeed = (): Feed => ({
  rows: [], after: "0", watermark: "0", unavailable: 0n, displayDropped: 0n,
});
const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const cursor = (value: unknown): bigint => {
  if (typeof value !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(value))
    throw new Error("Invalid cursor");
  const parsed = BigInt(value);
  if (parsed > MAX_CURSOR) throw new Error("Invalid cursor");
  return parsed;
};
const string = (v: unknown): v is string => typeof v === "string" && v.length <= 128;
const nullableString = (v: unknown) => v === null || string(v);
function isRow(row: unknown): row is DiagnosticRow {
  if (!isObject(row)) return false;
  return ["collection_sequence", "record_id", "trace_id", "recorded_at", "domain", "code", "outcome", "reason"]
    .every(k => string(row[k])) &&
    [5, 10, 20, 30, 40].includes(row.severity as number) &&
    nullableString(row.turn_id) && nullableString(row.operation_id) &&
    (row.duration_ms === null ||
      (Number.isSafeInteger(row.duration_ms) && Number(row.duration_ms) >= 0));
}
export function parseFrame(value: unknown, instanceId: string, after: string, filtered = 0): Frame {
  if (!isObject(value) || value.type !== "diagnostics" || value.instance_id !== instanceId ||
      !Array.isArray(value.records) || value.records.length > 64 ||
      typeof value.has_more !== "boolean") throw new Error("Invalid diagnostic frame");
  const start = cursor(after), end = cursor(value.next_after), high = cursor(value.high_watermark);
  const missing = cursor(value.unavailable_collected);
  if (!Number.isSafeInteger(filtered) || filtered < 0 || filtered + value.records.length > 64 ||
      start > end || end > high || missing > end - start ||
      BigInt(value.records.length + filtered) + missing !== end - start ||
      value.has_more !== (end < high)) throw new Error("Invalid diagnostic range");
  let previous = start;
  for (const row of value.records) {
    if (!isRow(row)) throw new Error("Invalid diagnostic record");
    const sequence = cursor(row.collection_sequence);
    if (sequence <= previous || sequence > end) throw new Error("Invalid diagnostic order");
    previous = sequence;
  }
  return value as unknown as Frame;
}
export function appendFrame(feed: Feed, frame: Frame): Feed {
  const combined = [...feed.rows, ...frame.records];
  return { rows: combined.slice(-MAX_ROWS), after: frame.next_after,
    watermark: frame.high_watermark, unavailable: feed.unavailable + BigInt(frame.unavailable_collected),
    displayDropped: feed.displayDropped + BigInt(Math.max(0, combined.length - MAX_ROWS)) };
}
