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
    for path in (MATRIX, ROADMAP, CHECKLIST, REFINEMENT):
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", _text(path)):
            if ":" in link:
                continue  # External URL; anchors/network availability not checked.
            target = (path.parent / unquote(link)).resolve()
            if not target.exists():
                missing.append((path.name, link))
    assert not missing, missing
