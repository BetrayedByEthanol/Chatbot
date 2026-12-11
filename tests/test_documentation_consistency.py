"""Static traceability checks; no database, provider or release decision.

Validate current tables, not historical snapshots. Canonical additions or
authority changes still require explicit requirements review.
"""
from collections import Counter
from pathlib import Path
import re
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
MATRIX = DOCS / "user-story-implementation-matrix.md"
ROADMAP = DOCS / "development-roadmap.md"
CHECKLIST = DOCS / "mvp-acceptance-checklist.md"
REFINEMENT = DOCS / "predictive-user-modeling-refinement.md"
AUDIT = DOCS / "roadmap-mvp-story-audit-2026-12-02.md"
STATUSES = ("I", "P", "M")


def _text(path):
    return path.read_text(encoding="utf-8")


def _section(text, start, end):
    return text.split(start, 1)[1].split(end, 1)[0]


def _cells(line):
    return [cell.strip() for cell in line.strip("|").split("|")]


def _stories():
    stories = {}
    phase = None
    for line in _text(MATRIX).splitlines():
        heading = re.match(r"^### Phase ([0-6])(?:\b|$)", line)
        if heading:
            phase = int(heading[1])
        match = re.match(r"^\| PPA-US-(\d{3}) —", line)
        if not match:
            continue
        key = match[1]
        assert phase is not None, key
        assert key not in stories, f"duplicate matrix story {key}"
        cells = _cells(line)
        authority, priority = cells[1].split("; ")
        status = cells[3].strip("*")
        assert status in STATUSES, key
        stories[key] = (phase, authority, priority, status)
    assert set(stories) == {f"{i:03d}" for i in range(1, 125)}
    return stories


def _counts(stories, keys):
    counts = Counter(stories[key][3] for key in keys)
    return tuple(counts[s] for s in STATUSES)


def test_matrix_phase_and_authority_totals_match_canonical_rows():
    stories = _stories()
    coverage = _section(_text(MATRIX), "## Coverage summary", "## MVP-04A")
    phases = {}
    authorities = {}
    total = None
    for line in coverage.splitlines():
        if not line.startswith("|"):
            continue
        cells = [v.strip("*") for v in _cells(line)]
        if len(cells) != 5 or not cells[1].isdigit():
            continue
        name, *numbers = cells
        values = tuple(map(int, numbers))
        if name.isdigit():
            assert int(name) not in phases
            phases[int(name)] = values
        elif name == "Total":
            assert total is None
            total = values
        else:
            assert name not in authorities
            authorities[name] = values
    assert set(phases) == set(range(7))
    for phase, values in phases.items():
        keys = [key for key, story in stories.items() if story[0] == phase]
        assert values == (len(keys), *_counts(stories, keys)), phase
    assert set(authorities) == {s[1] for s in stories.values()}
    for authority, values in authorities.items():
        keys = [key for key, story in stories.items() if story[1] == authority]
        assert values == (len(keys), *_counts(stories, keys)), authority
    assert total == (len(stories), *_counts(stories, stories))


def test_roadmap_phase_and_primary_crosswalk_counts_match_matrix():
    stories = _stories()
    text = _text(ROADMAP)
    phases = {}
    for line in _section(text, "## 2. Baseline", "## 3.").splitlines():
        if not re.match(r"^\| [0-6] —", line):
            continue
        cells = _cells(line)
        phase = int(cells[0][0])
        assert phase not in phases
        phases[phase] = (int(cells[1]), *map(int, cells[2].split(" / ")))
    assert set(phases) == set(range(7))
    for phase, values in phases.items():
        keys = [key for key, story in stories.items() if story[0] == phase]
        assert values == (len(keys), *_counts(stories, keys)), phase
    seen = []
    for line in _section(text, "## 7. Complete", "## 8.").splitlines():
        if not re.match(r"^\| (BASE|MVP|P2|P4|P5|P6|DEC)", line):
            continue
        track, size, counts, ids = _cells(line)
        keys = re.findall(r"\b\d{3}\b", ids)
        assert all(key in stories for key in keys), track
        assert int(size) == len(keys), track
        assert tuple(map(int, counts.split(" / "))) == _counts(stories, keys), track
        for key in keys:
            # Decision tracks are proposed-only; confirmed/mixed stories
            # belong to implementation/verification tracks.
            assert track.startswith("DEC-") == stories[key][1].startswith("Proposed"), key
        seen.extend(keys)
    assert Counter(seen) == Counter(stories.keys())


def test_initial_mvp_checklist_preserves_authority_and_matrix_status():
    stories = _stories()
    text = _text(CHECKLIST)
    mandatory = {}
    for line in _section(text, "## 3. Confirmed", "## 4.").splitlines():
        match = re.match(
            r"^- \[[ xX]\] \*\*PPA-US-(\d{3}) —.*?\*\* "
            r"\((.*?); (P[012]); matrix ([IPM])\)$",
            line,
        )
        if match:
            key, authority, priority, status = match.groups()
            assert key not in mandatory, key
            mandatory[key] = (authority, priority, status)
    proposals = {}
    for line in _section(text, "## 6. Proposed-only", "## 7.").splitlines():
        match = re.match(r"^\| PPA-US-(\d{3}) —", line)
        if match:
            key = match[1]
            assert key not in proposals, key
            cells = _cells(line)
            proposals[key] = (int(cells[1]), cells[2])
    expected_mandatory = {
        key: (authority, priority, status)
        for key, (phase, authority, priority, status) in stories.items()
        if phase in (0, 1) and authority.startswith("Confirmed")
    }
    expected_proposals = {
        key: (phase, status)
        for key, (phase, authority, _, status) in stories.items()
        if phase in (0, 1) and authority.startswith("Proposed")
    }
    assert mandatory == expected_mandatory
    assert proposals == expected_proposals


def test_traceability_relative_file_links_exist():
    missing = []
    for path in (MATRIX, ROADMAP, CHECKLIST, REFINEMENT, AUDIT):
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", _text(path)):
            if ":" in link:
                continue  # External URL; anchors/network availability not checked.
            target = (path.parent / unquote(link)).resolve()
            if not target.exists():
                missing.append((path.name, link))
    assert not missing, missing



def test_proposal_decisions_match_primary_crosswalk_and_mvp_register():
    stories = _stories()
    text = _text(ROADMAP)
    decisions = {}
    seen = []
    for line in _section(text, "## 5. Proposal", "## 6.").splitlines():
        if not re.match(r"^\| DEC-\d{2} —", line):
            continue
        name, ids, _ = _cells(line)
        decision = name.split(" —", 1)[0]
        assert decision not in decisions
        keys = re.findall(r"\b\d{3}\b", ids)
        assert keys and len(keys) == len(set(keys))
        decisions[decision] = set(keys)
        seen.extend(keys)
    assert set(decisions) == {f"DEC-{i:02d}" for i in range(1, 8)}
    proposed = {key for key, story in stories.items() if story[1].startswith("Proposed")}
    assert Counter(seen) == Counter(proposed)

    crosswalk = {}
    for line in _section(text, "## 7. Complete", "## 8.").splitlines():
        if re.match(r"^\| DEC-\d{2} —", line):
            track, _, _, ids = _cells(line)
            decision = track.split(" —", 1)[0]
            assert decision not in crosswalk
            crosswalk[decision] = set(re.findall(r"\b\d{3}\b", ids))
    assert decisions == crosswalk
    for line in _section(_text(CHECKLIST), "## 6. Proposed-only", "## 7.").splitlines():
        match = re.match(r"^\| PPA-US-(\d{3}) —", line)
        if match:
            decision = re.match(r"DEC-\d{2}", _cells(line)[3])
            assert decision and match[1] in decisions[decision[0]], match[1]


def test_capability_gap_definitions_have_unique_complete_inventory():
    text = _text(ROADMAP)
    gaps = re.findall(r"^\| (GAP-\d{2}) —", text, re.M)
    assert Counter(gaps) == Counter(f"GAP-{i:02d}" for i in range(1, 21))


def test_current_reconciliation_references_and_original_phase_exit_table():
    # Keep one discoverable current ledger, without editing historical
    # anchors or conflating implementation coverage with acceptance.
    checklist = _text(CHECKLIST)
    roadmap = _text(ROADMAP)
    assert len(re.findall(r"^## 2M\. Current reconciliation and continuation checkpoint", checklist, re.M)) == 1
    for path in (ROADMAP, MATRIX, CHECKLIST):
        assert "(roadmap-mvp-story-audit-2026-12-02.md)" in _text(path)
    exits = _section(roadmap, "## 6. Phase exits", "## 7. Complete")
    phases = re.findall(r"^\| ([0-6]) \|", exits, re.M)
    assert Counter(phases) == Counter(str(i) for i in range(7))


def test_phase35_supplemental_stories_and_exit_gate_stay_separate():
    plan=DOCS/"phase3-5-plan.md"
    stories=DOCS/"phase3-5-user-stories.md"
    candidate=DOCS/"p35-f1-inspection-observability.md"
    continuation=DOCS/"p35-f1b-consent-collection.md"
    closure=DOCS/"p35-f1-closure.md"
    f2=DOCS/"p35-f2a-developer-cli.md"
    f2b=DOCS/"p35-f2b-private-diagnostics.md"
    f2c=DOCS/"p35-f2c-processing-diagnostics.md"
    f2closure=DOCS/"p35-f2-closure.md"
    f3a=DOCS/"p35-f3a-model-registry.md"
    f3b=DOCS/"p35-f3b-runtime-routing.md"
    f3c=DOCS/"p35-f3c-validation-closure.md"
    f4a=DOCS/"p35-f4a-inference-accounting.md"
    ids=re.findall(r"^### PPA-US-(\d{3}) —",_text(stories),re.M)
    assert ids==[str(i) for i in range(145,163)]
    assert not set(ids)&set(_stories())
    assert re.findall(r"^\| E([1-7]) —",_text(plan),re.M)==list("1234567")
    for path in (plan,stories,candidate,continuation,closure,f2,f2b,f2c,f2closure,f3a,f3b,f3c,f4a):
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)",_text(path)):
            if ":" not in link:
                assert (path.parent/unquote(link)).resolve().exists(),(path.name,link)
    for path in (ROADMAP,stories):
        assert "(p35-f1-inspection-observability.md)" in _text(path)
        assert "(p35-f1b-consent-collection.md)" in _text(path)
        assert "(p35-f1-closure.md)" in _text(path)
        assert "(p35-f2a-developer-cli.md)" in _text(path)

        assert "(p35-f2b-private-diagnostics.md)" in _text(path)
        assert "(p35-f2c-processing-diagnostics.md)" in _text(path)
        assert "(p35-f2-closure.md)" in _text(path)
        assert "(p35-f3a-model-registry.md)" in _text(path)
        assert "(p35-f3b-runtime-routing.md)" in _text(path)
        assert "(p35-f3c-validation-closure.md)" in _text(path)
        assert "(p35-f4a-inference-accounting.md)" in _text(path)


def test_phase35_f7_ledger_covers_each_gate_and_supplemental_story():
    ledger=DOCS/"p35-f7-consolidated-acceptance.md"
    content=_text(ledger)
    assert re.findall(r"^\| E([1-7]) [^|]+\|",content,re.M)==list("1234567")
    assert re.findall(r"^\| (1[456]\d) \|",content,re.M)==[str(i) for i in range(145,163)]
    assert "formal exit BLOCKED / OPEN" in content
    for path in (ledger,DOCS/"phase3-5-plan.md",DOCS/"phase3-5-user-stories.md"):
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)",_text(path)):
            if ":" not in link:
                assert (path.parent/unquote(link)).resolve().exists(),(path.name,link)
    for path in (ROADMAP,DOCS/"phase3-5-plan.md",DOCS/"phase3-5-user-stories.md"):
        assert "(p35-f7-consolidated-acceptance.md)" in _text(path)


def test_phase35_f7a_protocol_and_runbook_links_are_explicit():
    path=DOCS/"p35-f7a-target-host-validation.md"
    content=_text(path)
    assert "target-host evidence NOT RUN" in content
    for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)",content,re.M):
        if ":" not in link:
            assert (path.parent/unquote(link)).resolve().exists(),(path.name,link)
    for entry in ("p35-f7-consolidated-acceptance.md","phase3-5-plan.md","phase3-5-user-stories.md"):
        assert "(p35-f7a-target-host-validation.md)" in _text(DOCS/entry)


def test_phase35_f7b_scope_is_explicit_and_unaccepted():
    path=DOCS/"p35-f7b-provider-verification.md"
    content=_text(path)
    assert "cloud-live BLOCKED" in content
    assert "VERIFY_OPENAI_SYNTHETIC" in content and "ACCEPT_LOCAL_ONLY" in content
    for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)",content,re.M):
        if ":" not in link:
            assert (path.parent/unquote(link)).resolve().exists(),(path.name,link)
    for entry in ("p35-f7-consolidated-acceptance.md","p35-f3c-validation-closure.md",
                  "phase3-5-plan.md","phase3-5-user-stories.md"):
        assert "(p35-f7b-provider-verification.md)" in _text(DOCS/entry)


def test_phase35_f7c_formal_gates_and_admin_residuals_preserved():
    path=DOCS/"p35-f7c-administrative-closure.md"
    content=_text(path)
    assert re.findall(r"^\| E([1-7]) [^|]+\|",content,re.M)==list("1234567")
    assert re.findall(r"^\| US-(15[789]|16[01]) [^|]+\|",content,re.M)==["157","158","159","160","161"]
    assert "formal Phase 3.5 exit OPEN/BLOCKED" in content
    for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)",content,re.M):
        if ":" not in link:
            assert (path.parent/unquote(link)).resolve().exists(),(path.name,link)
    for entry in ("p35-f7-consolidated-acceptance.md","phase3-5-plan.md","phase3-5-user-stories.md"):
        assert "(p35-f7c-administrative-closure.md)" in _text(DOCS/entry)
