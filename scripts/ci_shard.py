"""Whole-file pytest sharding and fail-closed coverage reconciliation.

Usage: python -m pytest -p scripts.ci_shard --ci-shard 0 --ci-manifest ...
Collect the full suite on both runners before deselecting. The duration
hints are scheduling inputs only, never an allowlist.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

# Largest 30 modules from PR 301's postgres-contracts.xml (seconds,
# rounded). Unknown/smaller modules use their collected item count.
WEIGHTS = {
    "test_phase4_autonomy": 286.2, "test_phase4_preparation": 231.0,
    "test_phase3_agent_operations": 225.3, "test_phase0_acceptance": 144.5,
    "test_p2f25_reversible_adaptation": 81.1, "test_goal_learning": 73.1,
    "test_p3_f75c_goal_research_suitability": 63.3,
    "test_mvp07b2_acceptance_performance": 48.1,
    "test_p3_f75b_research_task_completion": 42.1, "test_phase0_operations": 40.7,
    "test_p3_f93_navigation_boundaries": 40.2, "test_mvp03a4_goal_autonomy": 38.9,
    "test_p3_f76_consolidated_acceptance": 36.4, "test_phase2_cognition": 35.3,
    "test_adaptive_procedure_guidance": 34.0, "test_p2f16_integrated_cognition": 34.0,
    "test_p2f34a_suitability_point_validation": 30.9,
    "test_phase2_automatic_summaries": 30.2, "test_phase4_checkpoints": 26.2,
    "test_phase4_preemption": 25.8, "test_p2f24_feedback_attribution": 23.9,
    "test_procedure_runtime_branch": 23.5, "test_p2f13_prediction_lifecycle": 23.1,
    "test_p3_f92_durable_navigation": 21.9, "test_mvp06c_goal_cycles": 21.6,
    "test_p3_f74a_contextual_outcome_dialogue": 21.5,
    "test_p2f34b_feedback_point_validation": 21.3,
    "test_p3_f115_us047_acceptance": 21.0, "test_goal_dependency_run_gates": 21.0,
    "test_increment2_topic_context": 20.6,
}
SHARDS = ("0", "1")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(values, label):
    require(isinstance(values, list) and all(isinstance(v, str) for v in values),
            f"invalid {label}")
    require(len(values) == len(set(values)), f"duplicate {label}")
    return set(values)


def file_of(nodeid):
    return nodeid.split("::", 1)[0]


def partition(nodeids, mode="parallel"):
    """Return exact membership, keeping each file together and new files eligible."""
    require(mode in ("serial", "parallel"), "unknown partition mode")
    inventory = unique(nodeids, "collection node IDs")
    require(bool(inventory), "empty collection")
    counts = Counter(file_of(n) for n in inventory)
    require(all(p.startswith("tests/") and p.endswith(".py") for p in counts),
            "unexpected collected test path")
    if mode == "serial":
        return {"serial": inventory}
    weights = {p: WEIGHTS.get(Path(p).stem, max(1.0, count * 0.25))
               for p, count in counts.items()}
    files = {key: set() for key in SHARDS}
    loads = dict.fromkeys(SHARDS, 0.0)
    for path in sorted(counts, key=lambda p: (-weights[p], p)):
        key = min(SHARDS, key=lambda k: (loads[k], k))
        files[key].add(path)
        loads[key] += weights[path]
    result = {key: {n for n in inventory if file_of(n) in paths}
              for key, paths in files.items()}
    require(all(result.values()), "empty shard")
    return result


def pytest_addoption(parser):
    group = parser.getgroup("ci-shard")
    group.addoption("--ci-shard", choices=("0", "1", "serial"), default=None)
    group.addoption("--ci-manifest", default=None)


def pytest_configure(config):
    key = config.getoption("--ci-shard")
    path = config.getoption("--ci-manifest")
    if key is None:
        if path is not None:
            raise pytest.UsageError("--ci-manifest requires --ci-shard")
        return
    if not path or config.getoption("collectonly"):
        raise pytest.UsageError("CI sharding requires execution and --ci-manifest")
    config.pluginmanager.register(ShardReporter(key, Path(path)), "ci-shard-reporter")


class ShardReporter:
    def __init__(self, key, path):
        self.key = key
        self.path = path
        self.collected = []
        self.selected = []
        self.finished = []
        self.collection_skipped = []

    def pytest_collectreport(self, report):
        if report.skipped:
            self.collection_skipped.append(report.nodeid)

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        self.collected = [item.nodeid for item in items]
        mode = "serial" if self.key == "serial" else "parallel"
        selected = partition(self.collected, mode)[self.key]
        keep = [item for item in items if item.nodeid in selected]
        deselected = [item for item in items if item.nodeid not in selected]
        self.selected = [item.nodeid for item in keep]
        items[:] = keep
        if deselected:
            config.hook.pytest_deselected(items=deselected)

    def pytest_runtest_logreport(self, report):
        # Teardown is emitted for ordinary passes, skips, and setup failures.
        # Missing teardown after interruption must not count as executed.
        if report.when == "teardown":
            self.finished.append(report.nodeid)

    def pytest_sessionfinish(self, session, exitstatus):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "schema": 1, "shard": self.key,
            "sha": os.environ.get("GITHUB_SHA", ""),
            "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "exitstatus": int(exitstatus), "collected": self.collected,
            "selected": self.selected, "finished": self.finished,
            "collection_skipped": sorted(self.collection_skipped),
        }, indent=2) + "\n", encoding="utf-8")


def junit_identity(nodeid):
    """Match pytest's xunit1 classname/name convention, including parameters."""
    address, bracket, params = nodeid.partition("[")
    names = address.split("::")
    names[0] = names[0].removesuffix(".py").replace("/", ".")
    names[-1] += bracket + params
    return ".".join(names[:-1]), names[-1]


def merge_reports(root, output, mode):
    """Verify coverage and combine successful xunit1 reports without silent skips."""
    require(mode in ("parallel", "serial"), "unknown partition mode")
    keys = SHARDS if mode == "parallel" else ("serial",)
    manifests = []
    suites = []
    for key in keys:
        folder = Path(root) / f"postgres-shard-{key}"
        data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        require(data["schema"] == 1 and data["shard"] == key
                and data["exitstatus"] == 0, f"unsuccessful shard {key}")
        for field, env in (("sha", "GITHUB_SHA"), ("run_id", "GITHUB_RUN_ID")):
            require(data[field] == os.environ.get(env, ""),
                    f"wrong {field} in shard {key}")
        manifests.append(data)
        xml = ET.parse(folder / "postgres-contracts.xml").getroot()
        found = [xml] if xml.tag == "testsuite" else xml.findall("testsuite")
        require(len(found) == 1, f"unexpected JUnit structure in {key}")
        suites.append(found[0])

    baseline = manifests[0]
    all_ids = unique(baseline["collected"], "collection node IDs")
    skips = unique(baseline["collection_skipped"], "collection skips")
    expected = partition(baseline["collected"], mode)
    union = set()
    seen_cases = set()
    combined = ET.Element("testsuite", name="pytest")
    seen_collection_skips = set()
    for key, data, suite in zip(keys, manifests, suites):
        require(unique(data["collected"], "collection node IDs") == all_ids,
                "collection mismatch between shards")
        require(unique(data["collection_skipped"], "collection skips") == skips,
                "collection skip mismatch between shards")
        assigned = unique(data["selected"], "selected node IDs")
        require(assigned == expected[key], f"wrong selection in {key}")
        require(unique(data["finished"], "finished node IDs") == assigned,
                f"missing or extra executions in {key}")
        require(not union.intersection(assigned), "duplicate execution between shards")
        union.update(assigned)

        cases = suite.findall("testcase")
        require(len(cases) == len(assigned) + len(skips)
                and int(suite.get("tests", "-1")) == len(cases),
                f"JUnit count mismatch in {key}")
        require(int(suite.get("failures", "-1")) == 0
                and int(suite.get("errors", "-1")) == 0, f"JUnit failure in {key}")
        local_skips = set()
        local_cases = set()
        expected_cases = {junit_identity(n) for n in assigned}
        require(len(expected_cases) == len(assigned), f"ambiguous JUnit identities in {key}")
        for case in cases:
            require(case.find("failure") is None and case.find("error") is None,
                    f"JUnit failure in {key}")
            skipped = case.find("skipped")
            if skipped is not None and skipped.get("message") == "collection skipped":
                path = case.get("file")
                require(path in skips and path not in local_skips,
                        f"unexpected collection skip in {key}")
                local_skips.add(path)
                require((case.get("classname"), case.get("name")) == junit_identity(path),
                        f"wrong collection skip identity in {key}")
                if path in seen_collection_skips:
                    continue
                seen_collection_skips.add(path)
            else:
                local_identity = (case.get("classname"), case.get("name"))
                require(local_identity in expected_cases and local_identity not in local_cases,
                        f"wrong or duplicate JUnit execution in {key}")
                local_cases.add(local_identity)
            identity = (case.get("classname"), case.get("name"))
            require(all(v is not None for v in identity) and identity not in seen_cases,
                    f"duplicate or invalid JUnit case in {key}")
            seen_cases.add(identity)
            combined.append(case)
        require(local_skips == skips, f"JUnit collection skip mismatch in {key}")
        require(local_cases == expected_cases, f"JUnit execution identity mismatch in {key}")

    require(union == all_ids, "incomplete full-suite coverage")
    combined.set("tests", str(len(combined)))
    combined.set("errors", "0")
    combined.set("failures", "0")
    combined.set("skipped", str(sum(c.find("skipped") is not None for c in combined)))
    # Sum of shard suite times, not parallel wall-clock time.
    combined.set("time", f'{sum(float(s.get("time", "0")) for s in suites):.3f}')
    xml = ET.Element("testsuites", name="pytest tests")
    xml.append(combined)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(xml).write(output, encoding="utf-8", xml_declaration=True)
    return {"collected": len(all_ids), "executed": len(union),
            "collection_skips": len(skips), "junit_cases": len(combined),
            "shards": {key: len(expected[key]) for key in keys},
            "summed_suite_seconds": float(combined.get("time"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("parallel", "serial"), required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    summary = merge_reports(args.reports, args.output, args.mode)
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
