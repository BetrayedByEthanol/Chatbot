"""Driver-free tests for the CI-only sharding and coverage gate."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from scripts.ci_shard import junit_identity, merge_reports, partition


def test_partition_is_deterministic_complete_and_keeps_whole_files():
    nodes = [
        "tests/test_phase4_autonomy.py::test_heavy",
        "tests/test_phase4_autonomy.py::test_heavy_two",
        "tests/test_phase3_agent_operations.py::test_other",
        "tests/test_new_file.py::test_new[one::two]",
        "tests/test_new_file.py::test_new[three]",
        "tests/test_another_new.py::test_unknown",
    ]
    first = partition(nodes)
    assert first == partition(list(reversed(nodes)))
    assert not first["0"] & first["1"]
    assert first["0"] | first["1"] == set(nodes)
    for path in {n.split("::", 1)[0] for n in nodes}:
        assert sum(any(n.startswith(path + "::") for n in shard)
                   for shard in first.values()) == 1
    assert partition(nodes, "serial") == {"serial": set(nodes)}
    assert junit_identity(nodes[3]) == ("tests.test_new_file", "test_new[one::two]")
    with pytest.raises(ValueError, match="duplicate"):
        partition(nodes + nodes[:1])
    with pytest.raises(ValueError, match="empty shard"):
        partition(nodes[:2])


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    """Real pytest invocation, including a collection skip and test-level skip."""
    tmp_path = tmp_path_factory.mktemp("ci-shard-reports")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_first.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('value', ['one::two', 'three'])\n"
        "def test_param(value): assert value\n"
        "@pytest.mark.skip(reason='fixture test skip')\n"
        "def test_skipped(): pass\n", encoding="utf-8")
    (tests / "test_second.py").write_text(
        "class TestNested:\n"
        "    def test_pass(self): assert True\n", encoding="utf-8")
    (tests / "test_collection_skip.py").write_text(
        "import pytest\n"
        "pytest.skip('fixture collection skip', allow_module_level=True)\n",
        encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONPATH"] = str(root)
    for shard in ("0", "1", "serial"):
        folder = tmp_path / f"postgres-shard-{shard}"
        folder.mkdir()
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "scripts.ci_shard",
             "--ci-shard", shard, "--ci-manifest", str(folder / "manifest.json"),
             "--junitxml", str(folder / "postgres-contracts.xml"),
             "-o", "junit_family=xunit1"],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    return tmp_path


def test_real_shards_and_serial_have_identical_case_identities(reports):
    parallel = reports / "parallel.xml"
    serial = reports / "serial.xml"
    p = merge_reports(reports, parallel, "parallel")
    s = merge_reports(reports, serial, "serial")
    assert p["collected"] == p["executed"] == s["executed"] == 4
    assert p["junit_cases"] == s["junit_cases"] == 5
    assert p["collection_skips"] == s["collection_skips"] == 1

    def identities(path):
        return {(c.get("classname"), c.get("name"))
                for c in ET.parse(path).iter("testcase")}

    assert identities(parallel) == identities(serial)
    assert ET.parse(parallel).find("testsuite").get("skipped") == "2"


@pytest.mark.parametrize("kind", ["missing", "duplicate", "inventory", "exitstatus",
                                  "wrong-sha", "xml-case", "xml-count"])
def test_gate_rejects_incomplete_or_corrupt_evidence(reports, tmp_path, kind):
    for key in ("0", "1"):
        name = f"postgres-shard-{key}"
        shutil.copytree(reports / name, tmp_path / name)
    folder = tmp_path / "postgres-shard-0"
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_text())
    if kind == "missing":
        data["finished"].pop()
    elif kind == "duplicate":
        data["finished"].append(data["finished"][0])
    elif kind == "inventory":
        data["collected"].append("tests/test_new.py::test_missing")
    elif kind == "exitstatus":
        data["exitstatus"] = 1
    elif kind == "wrong-sha":
        data["sha"] += "-wrong"
    else:
        path = folder / "postgres-contracts.xml"
        xml = ET.parse(path)
        case = xml.find("testsuite/testcase")
        if kind == "xml-case":
            case.set("name", "unexpected_test")
        else:
            xml.find("testsuite").remove(case)
        xml.write(path, encoding="utf-8")
    manifest.write_text(json.dumps(data))
    output = tmp_path / "should-not-exist.xml"
    with pytest.raises(ValueError):
        merge_reports(tmp_path, output, "parallel")
    assert not output.exists()
