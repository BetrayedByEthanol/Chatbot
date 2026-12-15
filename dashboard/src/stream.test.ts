import test from "node:test";
import assert from "node:assert/strict";
import { appendFrame, initialFeed, parseFrame, MAX_ROWS } from "./stream.ts";
const instance = "test-instance";
function row(sequence: bigint) {
  return {collection_sequence: String(sequence), record_id: String(sequence), trace_id: "trace",
    recorded_at: "2026-01-01T00:00:00Z", severity: 20, domain: "APPLICATION",
    code: "SESSION_AUTHENTICATED", outcome: "SUCCESS", reason: "COMPLETED",
    turn_id: null, operation_id: null, duration_ms: null};
}
function frame(after: bigint, count: number, gap = 0n) {
  return {type: "diagnostics", instance_id: instance,
    records: Array.from({length: count}, (_, i) => row(after + gap + BigInt(i + 1))),
    next_after: String(after + gap + BigInt(count)), high_watermark: String(after + gap + BigInt(count)),
    has_more: false, unavailable_collected: String(gap)};
}
test("resumes without precision loss and distinguishes collection gaps", () => {
  const start = 9007199254740993n;
  const feed = {...initialFeed(), after: String(start)};
  const page = parseFrame(frame(start, 1, 2n), instance, feed.after);
  const next = appendFrame(feed, page);
  assert.equal(next.after, "9007199254740996");
  assert.equal(next.unavailable, 2n);
  assert.equal(next.rows.length, 1);
});
test("rejects foreign, replayed and inconsistent pages", () => {
  assert.throws(() => parseFrame(frame(0n, 1), "foreign", "0"));
  assert.throws(() => parseFrame(frame(0n, 1), instance, "1"));
  assert.throws(() => parseFrame({...frame(0n, 1), unavailable_collected: "1"}, instance, "0"));
  assert.throws(() => parseFrame({...frame(0n, 0), high_watermark: "9223372036854775808"}, instance, "0"));
});
test("display is bounded independently of owner retention", () => {
  let feed = initialFeed();
  for (let i=0; i<5; i++) {
    feed = appendFrame(feed, parseFrame(frame(BigInt(feed.after), 64), instance, feed.after));
  }
  assert.equal(feed.rows.length, MAX_ROWS);
  assert.equal(feed.displayDropped, 64n);
  assert.equal(feed.unavailable, 0n);
  assert.equal(feed.after, "320");
});
