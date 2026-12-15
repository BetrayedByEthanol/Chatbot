import assert from "node:assert/strict";
import test from "node:test";
import { config, goalForest, groupViews, newQuery, pageMatches, pinLabel, privateStamp, qualificationLabel } from "./memory_workflow.ts";
import type { Page, Row } from "./memory_workflow.ts";

const row=(id:string,parent:string|null,depth:string,present:boolean|null):Row=>({
  id,at:"2026-01-01T00:00:00Z",metadata:{goal_id:id,parent_goal_id:parent,depth,parent_present:present},
  source_status:"NOT_CHECKED",content:null,content_truncated:false,
});
test("exact parent graph nests only complete valid page-local ancestry",()=>{
  const root=row("a",null,"0",null),child=row("b","a","1",true),grand=row("c","b","2",true);
  const forest=goalForest([grand,child,root]);
  assert.equal(forest.roots.length,1);
  assert.equal(forest.roots[0].row.id,"a");
  assert.equal(forest.roots[0].children[0].row.id,"b");
  assert.equal(forest.roots[0].children[0].children[0].row.id,"c");
  assert.deepEqual(forest.unresolved,[]);
  const partial=goalForest([grand,child]);
  assert.equal(partial.roots.length,0);
  assert.deepEqual(partial.unresolved.map(x=>x.reason),["PAGE_BOUNDARY","PAGE_BOUNDARY"]);
});
test("cycles, unavailable edges and inconsistent depth stay visible without inferred roots",()=>{
  const forest=goalForest([
    row("a","b","1",true),row("b","a","2",true),row("c","missing","1",false),
    row("root",null,"0",null),row("wrong","root","2",true),row("child","wrong","2",true),
  ]);
  assert.deepEqual(forest.roots.map(n=>n.row.id),["root"]);
  assert.deepEqual(forest.unresolved.map(n=>[n.row.id,n.reason]),[
    ["a","CYCLE"],["b","CYCLE"],["c","UNAVAILABLE_EDGE"],["wrong","INVALID_EDGE"],["child","INVALID_EDGE"]]);
});
const stamp={instance_id:"instance",observed_at:"2026-01-01T00:00:00Z",
  evidence_revision:"9007199254740993",display_until:"2026-01-01T00:00:30Z"};
test("explicit private scope and exact view never authorize a metadata response carrying content",()=>{
  const page:Page={...stamp,view:"memory",content_scope:"MEMORY",records:[],next_before:null,truncated:false};
  const query=newQuery("memory");
  assert.equal(pageMatches(page,query,"instance",true),true);
  assert.equal(pageMatches(page,query,"foreign",true),false);
  assert.equal(pageMatches(page,newQuery("episodes"),"instance",true),false);
  assert.deepEqual(privateStamp({kind:"page",value:page},"instance","MEMORY"),stamp);
  assert.equal(privateStamp({kind:"page",value:page},"instance","WORKFLOW"),null);
  assert.equal(privateStamp({kind:"page",value:{...page,display_until:null}},"instance","MEMORY"),null);
  assert.equal(pageMatches({...page,content_scope:null,display_until:null},query,"instance",false),true);
  assert.equal(pageMatches({...page,content_scope:null,records:[{...row("x",null,"0",null),content:{value_text:"private"}}]},
    query,"instance",false),false);
});
test("version pins and recorded state do not imply execution authority",()=>{
  assert.equal(pinLabel("9007199254740993","9007199254740994"),"Different from observed head (retained pin)");
  assert.equal(pinLabel("2","2"),"Matches observed head");
  assert.equal(pinLabel(null,"2"),"NOT_RECORDED");
  assert.match(qualificationLabel({...row("x",null,"0",null),source_status:"ELIGIBLE"}),/not execution authority/);
  assert.match(qualificationLabel({...row("x",null,"0",null),source_status:"WITHHELD"}),/Withheld/);
  assert.equal(config("memory").scope,"MEMORY");
  assert.equal(config("templates").scope,undefined);
  assert.equal(groupViews("Memory").length,11);
  assert.equal(groupViews("Conversation").length,7);
  assert.equal(groupViews("Goals & procedures").length,9);
});
