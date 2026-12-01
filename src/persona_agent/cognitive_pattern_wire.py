"""K request-local historical evidence roles; not a new Memory contract.

Complete classification is checkable. Semantic relevance, event identity
and whether the hypothesis respects exceptions still require evaluation.
"""
from .cognitive_contracts import CognitiveFailureCode, InvalidCognitiveProposal

EPISODE_ROLES = ("SUPPORT", "COUNTER", "UNRELATED", "UNCERTAIN")

# Keep the measured J base prompt exact; replace its old wire-field clause
# only for K when a pattern is possible.
OLD_PATTERN_FIELDS = (
    "Optional second top-level JSON key 'patterns' (0 to 2 items), each with "
    "'topic', 'hypothesis', 'supporting_episode_ids' (2 to 6), "
    "'counter_episode_ids' (0 to 4, at most six total)."
)
NEW_PATTERN_FIELDS = (
    "Optional second top-level JSON key 'patterns' (0 to 2 items), each with "
    "'episode_roles' (one role per supplied E alias), 'topic', and 'hypothesis'. "
    "Do not output supporting_episode_ids or counter_episode_ids; the host derives them."
)

OLD_HISTORY_GUIDANCE = (
    "Assess historical patterns separately even when ordinary proposals are empty. "
    "Require at least two distinct relevant experiences; avoid counting retellings or common vocabulary as recurrence. "
    "Use supporting_episode_ids for evidence of the proposed tendency and counter_episode_ids for relevant exceptions. "
    "Qualify the tendency; do not invent a causal rule. Report dates do not prove distinct events."
)
K_HISTORY_GUIDANCE = """Assess historical patterns separately from ordinary reflections. First identify a specific comparable behavior and outcome relevant to the current topic. Retrieval matches and common words are not proof of recurrence. Read original user_quote as the evidence; episode topic/description are context, not independent corroboration. Report dates are not event dates. Do not count retellings of one experience as additional support.
For each proposed tendency assign exactly one episode_roles value to EVERY supplied E alias: SUPPORT = a distinct reported experience exhibiting the same specific tendency; COUNTER = a relevant exception or contrary outcome under comparable conditions; UNRELATED = different behavior or context that does not test the tendency; UNCERTAIN = relevance or event identity is too ambiguous, or a duplicate report of an already counted event. Use roles relative to this particular hypothesis, not globally. Do not invent missing aliases. Need at least two distinct comparable SUPPORT experiences; if not, omit the pattern. Do not force a pattern to classify all episodes; an empty patterns array is valid.
Compose one cautious hypothesis limited to the supported experiences. Incorporate relevant COUNTER outcomes in the hypothesis itself, even if they prevent a simple rule. A single exception shows what happened once, not what will work reliably or why. Avoid frequency estimates, diagnoses, causes, motives or new conditions not established by these reports. Do not hide contrary evidence as UNRELATED merely because it weakens the claim.
Examples only: two reports of a delivery arriving late during a storm, plus a timely delivery during another storm, can support a limited observation that delays occurred during two storms but were not inevitable; not that storms always cause delays. Two descriptions of the same delayed delivery count once. Reading about logistics and scheduling a party do not establish a recurring delivery behavior. A mixed set without two comparable supporting experiences warrants no pattern.
Return episode_roles, topic and hypothesis only for each pattern. Do not output old evidence lists, additional reasoning, or role rationales. The host derives the support/counter lists. The ordinary proposal wire and selection policy remain unchanged."""


def scoped_pattern_schema(schema: dict, aliases: list[str]) -> None:
    """Replace only the pattern definition on a request-local schema.

    Exact keys avoid provider-dependent uniqueItems/array uniqueness support.
    At least two SUPPORT roles is enforced by the host, not by an expansive
    combinatorial schema. The canonical total bound is retained.
    """
    pattern = schema["$defs"]["PatternProposal"]
    properties = pattern["properties"]
    pattern["properties"] = {
        "episode_roles": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                alias: {"type": "string", "enum": list(EPISODE_ROLES)}
                for alias in aliases
            },
            "required": list(aliases),
            "description": "Classify each supplied episode relative to this proposed tendency.",
        },
        "topic": properties["topic"],
        "hypothesis": properties["hypothesis"],
    }
    pattern["required"] = ["episode_roles", "topic", "hypothesis"]
    pattern["properties"]["hypothesis"]["description"] = (
        "Bounded recurring tendency incorporating relevant counterexamples, "
        "without invented causes or conditions."
    )


def resolve_pattern_roles(proposal, episodes, candidates):
    """Validate full role coverage and translate to unchanged canonical IDs.

    Enforce the Memory owner's existing exact-report/source distinction at
    the wire boundary for K, but never claim semantic event deduplication.
    Noncited episodes remain pinned by existing job lineage.
    """
    def invalid():
        return InvalidCognitiveProposal(
            "invalid historical pattern role classification",
            code=CognitiveFailureCode.INVALID_PATTERN_ROLES,
        )

    if not isinstance(proposal, dict) or set(proposal) != {"episode_roles", "topic", "hypothesis"}:
        raise invalid()
    roles = proposal["episode_roles"]
    if (not isinstance(roles, dict) or set(roles) != set(episodes)
            or not 2 <= len(episodes) <= 6
            or any(not isinstance(role, str) or role not in EPISODE_ROLES
                   for role in roles.values())):
        raise invalid()
    support = [episodes[alias] for alias in episodes if roles[alias] == "SUPPORT"]
    counter = [episodes[alias] for alias in episodes if roles[alias] == "COUNTER"]
    refs = support + counter
    if not 2 <= len(support) <= 6 or len(counter) > 4 or len(refs) > 6 or len(set(refs)) != len(refs):
        raise invalid()
    by_id = {str(ep.episode_id): ep for ep in candidates}
    if any(ref not in by_id for ref in refs):
        raise invalid()
    cited = [by_id[ref] for ref in refs]
    if (len({ep.source_turn_id for ep in cited}) != len(cited)
            or len({" ".join(ep.source_quote.casefold().split()) for ep in cited}) != len(cited)):
        raise invalid()
    return {"topic": proposal["topic"], "hypothesis": proposal["hypothesis"],
            "supporting_episode_ids": support, "counter_episode_ids": counter}
