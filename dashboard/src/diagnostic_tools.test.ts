import assert from "node:assert/strict";
import test from "node:test";
import { initialQuery, logPage, metadataExport, currentLevelChange, failureLabel } from "./diagnostic_tools.ts";
import type { Export, LevelChange, LevelSnapshot, LogPage, LogQuery } from "./diagnostic_tools.ts";

const query:LogQuery={...initialQuery(),after:"9007199254740993",minimum_level:"WARNING",domain:"MODEL",
  operation_id:"operation",turn_id:"turn",trace_id:"trace"};
const page:LogPage={type:"diagnostics",instance_id:"instance",query,filtered:2,has_more:true,
  next_after:"9007199254740998",high_watermark:"9007199254740999",unavailable_collected:"2",
  records:[{collection_sequence:"9007199254740996",record_id:"record",trace_id:"trace",recorded_at:"2026-01-01T00:00:00Z",
    severity:30,domain:"MODEL",code:"INFERENCE_FINISHED",outcome:"FAILED",reason:"MODEL_UNAVAILABLE",
    turn_id:"turn",operation_id:"operation",duration_ms:0}]};
test("filtered scans distinguish omitted rows from retention gaps and preserve bigint cursors",()=>{
  assert.deepEqual(logPage(page,"instance",query),page);
  assert.throws(()=>logPage({...page,filtered:1},"instance",query));
  assert.throws(()=>logPage({...page,filtered:undefined as unknown as number},"instance",query));
  assert.throws(()=>logPage({...page,filtered:65},"instance",query));
  assert.throws(()=>logPage({...page,instance_id:"foreign"},"instance",query));
  assert.throws(()=>logPage({...page,records:[{...page.records[0],operation_id:"other"}]},"instance",query));
  assert.throws(()=>logPage({...page,records:[{...page.records[0],severity:20}]},"instance",query));
  assert.throws(()=>logPage({...page,query:{...query,turn_id:"other"}},"instance",query));
  const empty={...page,records:[],filtered:3};
  assert.deepEqual(logPage(empty,"instance",query),empty);
});
test("metadata export projects only allowlisted keys and rejects private content mode",()=>{
  const value:Export={format:"persona-diagnostic-metadata.v1",metadata_only:true,private_content_included:false,
    access_audit:"READ_METADATA",page:{...page,records:[{...page.records[0],prompt:"private marker"} as LogPage["records"][number]]}};
  const exported=metadataExport(value,"instance",query);
  assert.deepEqual(exported.page,page);
  assert.ok(!JSON.stringify(exported).includes("private marker"));
  assert.throws(()=>metadataExport({...value,private_content_included:true as unknown as false},"instance",query));
  assert.throws(()=>metadataExport(value,"foreign",query));
});
test("level changes require observed epoch/revision and supported live producer",()=>{
  const snapshot:LevelSnapshot={epoch:"epoch",revision:"9007199254740993",effective_level:"INFO",
    application_control:"SUPPORTED",workers:[],audit:[],audit_truncated:false,
    audit_persistence:"RUNTIME_LIFETIME",raw_content_enabled:false};
  const change:LevelChange={expected_epoch:"epoch",expected_revision:snapshot.revision,level:"TRACE"};
  assert.equal(currentLevelChange(snapshot,change),true);
  assert.equal(currentLevelChange({...snapshot,epoch:"other"},change),false);
  assert.equal(currentLevelChange({...snapshot,revision:"9007199254740994"},change),false);
  assert.equal(currentLevelChange({...snapshot,application_control:"UNSUPPORTED"},change),false);
  assert.equal(currentLevelChange({...snapshot,application_control:"DRAINING"},change),false);
  assert.equal(currentLevelChange(null,change),false);
});
test("unknown external outcome is not ordinary failure or permission to retry",()=>{
  assert.match(failureLabel("OUTCOME_UNKNOWN"),/quarantined; no retry/);
  assert.equal(failureLabel("FAILED"),"Owner records FAILED");
});
