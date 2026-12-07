#!/usr/bin/env python3
"""Opt-in synthetic contextual Goal semantic diagnostic. No production DB/data.

Labels are draft author judgments. Report observed outputs, not formal acceptance.
"""
import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

from persona_agent.goal_plan_semantics import SemanticPlanContext,evaluate_context
from persona_agent.model_gateway import OllamaChatGateway

LABEL_STATUS="DRAFT_AUTHOR_LABELED_NOT_INDEPENDENT"
CORPUS_VERSION="p3-f84.goal-plan-semantics.v1"


def run(path,model,base_url):
    raw=Path(path).read_bytes()
    if len(raw)>160000:
        raise ValueError("synthetic corpus exceeds budget")
    corpus=json.loads(raw)
    if corpus.get("version")!=CORPUS_VERSION or corpus.get("annotation_status")!=LABEL_STATUS:
        raise ValueError("unexpected corpus authority")
    rows=corpus["examples"]
    if not 1<=len(rows)<=64 or len({r["id"] for r in rows})!=len(rows):
        raise ValueError("unexpected corpus size or identity")
    gateway=OllamaChatGateway(model=model,base_url=base_url,max_response_chars=12000)
    results=[]
    for row in rows:
        context=SemanticPlanContext.model_validate(row["context"])
        started=perf_counter()
        result={"id":row["id"],"draft":row["draft"]}
        try:
            model_id,finding,recommendation=evaluate_context(context,gateway)
            verdicts={(f.kind,str(f.entity_id)):f.verdict for f in finding.findings}
            ordered=[verdicts[(i.kind,str(i.entity_id))] for i in context.items]
            result.update(model_id=model_id,model_finding=finding.model_dump(mode="json"),
                          owner_recommendation=recommendation,verdicts=ordered,
                          draft_recommendation_match=recommendation==row["draft"]["recommendation"],
                          draft_verdict_match=ordered==row["draft"]["verdicts"])
        except Exception as exc:
            # Do not log transport internals or fabricate a semantic finding.
            result.update(error=type(exc).__name__)
        result["elapsed_ms"]=round((perf_counter()-started)*1000,2)
        results.append(result)
    return {"version":CORPUS_VERSION,"annotation_status":LABEL_STATUS,
            "corpus_sha256":hashlib.sha256(raw).hexdigest(),"requested_model":model,
            "formal_acceptance":False,"results":results}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model",required=True)
    parser.add_argument("--base-url",default="http://127.0.0.1:11434")
    parser.add_argument("--corpus",type=Path,default=Path(__file__).resolve().parents[1]/"scenarios"/"p3_f84_goal_plan_semantics.json")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    report=run(args.corpus,args.model,args.base_url)
    args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    print(f"Wrote {len(report['results'])} synthetic observations; no acceptance implied.")


if __name__=="__main__":
    main()
