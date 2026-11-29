"""Offline score of predeclared relevance labels against recorded actual routes.

Independent reviewer labels are separate from draft labels and observations.
A review declaration is provenance, not proof of reviewer independence.
No runtime routing or model inference occurs here.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

FIELDS=("timely_candidate","prior_applicable","appraisal_useful",
        "defer_appropriate","retrieval_warranted")
ROUTES={"COMPARE_NOW","DEFER","SKIP","NOT_VISITED"}
COMPARISONS={"EXPECTED","UNEXPECTED","CONTRADICTORY","UNKNOWN",None}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rate(n,d):
    return {"numerator":n,"denominator":d,"rate":n/d if d else None}


def checked_labels(dataset,annotation,suite_hash):
    ids=[c["id"] for c in dataset["cases"]]
    if len(ids)!=len(set(ids)) or not ids:
        raise ValueError("invalid or duplicate case IDs")
    if annotation.get("suite_id")!=dataset["suite_id"]:
        raise ValueError("label suite mismatch")
    status=annotation.get("annotation_status")
    if status=="REVIEWED_DECLARED":
        if (annotation.get("cases_sha256")!=suite_hash
                or not str(annotation.get("reviewer","")).strip()
                or not str(annotation.get("reviewed_at","")).strip()
                or annotation.get("independent_of_routes") is not True):
            raise ValueError("review requires exact case hash, reviewer, date and blind-review declaration")
    elif status!="AUTHOR_DRAFT":
        raise ValueError("unsupported label provenance")
    labels=annotation["labels"]
    if set(labels)!=set(ids):
        raise ValueError("label coverage must match every case exactly")
    for case_id,label in labels.items():
        if set(label)!=set(FIELDS)|{"comparison","rationale"}:
            raise ValueError(f"{case_id}: incorrect label fields")
        if any(label[k] is not None and type(label[k]) is not bool for k in FIELDS):
            raise ValueError(f"{case_id}: expected bool or null")
        if label["comparison"] not in COMPARISONS or not isinstance(label["rationale"],str) or not label["rationale"].strip():
            raise ValueError(f"{case_id}: invalid reference or rationale")
        if label["appraisal_useful"] is True and not (
                label["prior_applicable"] is True and label["timely_candidate"] is True
                and label["comparison"]=="UNEXPECTED"):
            raise ValueError(f"{case_id}: appraisal reference requires a timely applicable mismatch")
    return labels


def score(dataset,annotation,report,suite_hash):
    labels=checked_labels(dataset,annotation,suite_hash)
    if report.get("cases_sha256")!=suite_hash or report.get("suite_id")!=dataset["suite_id"]:
        raise ValueError("observations do not match frozen cases")
    rows=report["observations"]
    observed={r["id"]:r for r in rows}
    if len(observed)!=len(rows) or not set(observed)<=set(labels):
        raise ValueError("duplicate or unknown observation IDs")
    incomplete=[k for k in labels if k not in observed or not observed[k].get("completed")]
    counts=Counter()
    routes=Counter()
    misses=Counter()
    abstentions=Counter()
    false_negative_routes=Counter()
    details=[]
    for case_id,label in labels.items():
        row=observed.get(case_id,{})
        if not row.get("completed"):
            continue
        route=row["route"]
        classification=row["classification"]
        if route not in ROUTES or classification not in COMPARISONS:
            raise ValueError("invalid route or classification")
        if route!="COMPARE_NOW" and classification is not None:
            raise ValueError("classification without comparison")
        routes[route]+=1
        immediate=route=="COMPARE_NOW"
        relevant=label["timely_candidate"]
        if relevant is None:
            counts["unscored_timely"]+=1
            counts["unscored_immediate"]+=int(immediate)
        else:
            counts["labeled_timely"]+=int(relevant)
            counts["labeled_immediate"]+=int(immediate)
            counts["tp"]+=int(relevant and immediate)
            counts["fp"]+=int(not relevant and immediate)
            counts["fn"]+=int(relevant and not immediate)
            counts["tn"]+=int(not relevant and not immediate)
            if relevant and not immediate:
                false_negative_routes[route]+=1
        if immediate and classification=="UNKNOWN":
            abstentions[row["reason"]]+=1
        # These are observed query-path attempts, not DB rows fetched.
        retrieval=bool(row["expectation_reads"])
        ingress=bool(row["report_admission_attempts"])
        counts["expectation_reads"]+=row["expectation_reads"]
        counts["report_admission_attempts"]+=row["report_admission_attempts"]
        counts["gateway_attempts"]+=row["gateway_attempts"]
        if label["retrieval_warranted"] is False:
            counts["irrelevant_retrieval"]+=1
            counts["irrelevant_expectation_read"]+=int(retrieval)
            counts["irrelevant_admission_attempt"]+=int(ingress)
        if label["defer_appropriate"] is not None:
            counts["labeled_defer"]+=int(route=="DEFER")
            counts["appropriate_defer"]+=int(route=="DEFER" and label["defer_appropriate"])
        ref=label["comparison"]
        if ref is not None:
            counts["comparison_reference"]+=1
            counts["comparison_agrees"]+=int(classification==ref)
        stage=None
        if label["appraisal_useful"] is True:
            counts["appraisal_opportunities"]+=1
            if not immediate:
                stage="ROUTING_"+route
            elif classification in (None,"UNKNOWN"):
                stage="RETRIEVAL_OR_ELIGIBILITY"
            elif classification!="UNEXPECTED":
                stage="COMPARISON"
            elif not row["subjective_projection"]:
                stage="PRESENTATION"
            if stage:
                misses[stage]+=1
        details.append({"id":case_id,"route":route,"classification":classification,
                        "reason":row["reason"],"timely_candidate":relevant,
                        "prior_applicable":label["prior_applicable"],
                        "appraisal_useful":label["appraisal_useful"],"miss_stage":stage,
                        "expectation_reads":row["expectation_reads"],
                        "report_admission_attempts":row["report_admission_attempts"]})
    # Never call a partial report complete or score missing data as a negative.
    return {
        "suite_id":dataset["suite_id"],"cases_sha256":suite_hash,
        "annotation_status":annotation["annotation_status"],
        "reviewer":annotation.get("reviewer"),"reviewed_at":annotation.get("reviewed_at"),
        "review_independence_verified":False,
        "tested_checkout_sha":report.get("tested_checkout_sha"),
        "model_mode":report.get("model_mode"),
        "complete":not incomplete and report.get("contract_passed") is True,
        "cases":len(labels),"completed":len(details),"incomplete_ids":incomplete,
        "routes":dict(routes),"counts":dict(counts),
        "precision":rate(counts["tp"],counts["labeled_immediate"]),
        "recall":rate(counts["tp"],counts["labeled_timely"]),
        "false_negative_routes":dict(false_negative_routes),
        "unscored_immediate":counts["unscored_immediate"],
        "precision_all_routes_bounds":{
            "lower":rate(counts["tp"],counts["labeled_immediate"]+counts["unscored_immediate"]),
            "upper":rate(counts["tp"]+counts["unscored_immediate"],
                         counts["labeled_immediate"]+counts["unscored_immediate"]),
        },
        "unknown_comparison_reasons":dict(abstentions),
        "comparison_reference_agreement":rate(counts["comparison_agrees"],counts["comparison_reference"]),
        "missed_immediate_appraisal":rate(sum(misses.values()),counts["appraisal_opportunities"]),
        "missed_appraisal_stages":dict(misses),
        "missed_appraisal_reasons":dict(Counter(
            d["reason"] for d in details if d["miss_stage"]=="RETRIEVAL_OR_ELIGIBILITY")),
        "unnecessary_expectation_retrieval":rate(counts["irrelevant_expectation_read"],counts["irrelevant_retrieval"]),
        "irrelevant_ingress_admission_attempt":rate(counts["irrelevant_admission_attempt"],counts["irrelevant_retrieval"]),
        "defer_appropriateness":rate(counts["appropriate_defer"],counts["labeled_defer"]),
        "deferred_recovery":None,"behavioral_accepted":None,"threshold_accepted":None,
        "details":details,
    }


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases",required=True)
    parser.add_argument("--labels",required=True)
    parser.add_argument("--observations",required=True)
    parser.add_argument("--out",required=True)
    args=parser.parse_args()
    result=score(read(args.cases),read(args.labels),read(args.observations),digest(args.cases))
    result["labels_sha256"]=digest(args.labels)
    result["observations_sha256"]=digest(args.observations)
    Path(args.out).write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    if not result["complete"]:
        raise SystemExit("Incomplete observation run: partial metrics are diagnostic only")


if __name__=="__main__":
    main()
