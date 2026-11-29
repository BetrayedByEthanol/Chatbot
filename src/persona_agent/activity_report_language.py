"""Conservative alternate surface forms for explicit user-reported occasions.

No semantic activity aliasing, topic inference, pronoun resolution, or model
authority. This parser does not retrieve state. A report remains a user claim,
never independently verified completion. Relative dates require the
host-supplied local calendar date frozen at receipt. No UTC assumption.
The old absolute-date grammar remains unchanged.
"""
from datetime import datetime,timedelta
import re

MAX_REPORT_CHARS=120
_DEFER_PREFIX="for later review: "
_DATE=r"(?:today|yesterday|(?:[1-9]|[12][0-9]|30|one|two|three|four|five|six|seven|eight|nine|ten) days? ago)"
_VERB=r"(?:completed|finished|got through|managed to finish|did not complete|didn't complete|did not finish|didn't finish|never got around to)"
_ACTIVITY=r"[a-z][a-z0-9 -]{1,63}?"
_FRONT=re.compile(
    rf"(?P<when>{_DATE}),? I (?:(?:finally) )?(?P<verb>{_VERB}) my (?P<activity>{_ACTIVITY})\.",
    re.I|re.ASCII,
)
_BACK=re.compile(
    rf"I (?:(?:finally) )?(?P<verb>{_VERB}) my (?P<activity>{_ACTIVITY}) (?P<when>{_DATE})\.",
    re.I|re.ASCII,
)
# Do not turn clauses, alternatives, guesses or temporal qualifiers into an
# exact activity key. No attempt to recognize every possible English idiom.
_UNSAFE_ACTIVITY=re.compile(
    r"\b(?:and|or|but|if|unless|maybe|perhaps|probably|not|never|"
    r"today|yesterday|tomorrow|ago|when|while|because|instead|either|both)\b",
    re.I|re.ASCII,
)
_WORD_DAYS=dict(zip(("one","two","three","four","five","six","seven","eight","nine","ten"),
                    range(1,11)))
_POSITIVE={"completed","finished","got through","managed to finish"}


def deferred_body(text):
    """Explicit user request for later review; never a new operation grant."""
    if (len(text)<=MAX_REPORT_CHARS and text.lower().startswith(_DEFER_PREFIX)
            and not any(c in text for c in "\r\n\t")):
        return text[len(_DEFER_PREFIX):]
    return None


def receipt_local_date(value):
    """Extract the original host-captured date without consulting today's zone."""
    if value is None:
        return None
    try:
        local=datetime.fromisoformat(value)
    except (TypeError,ValueError):
        return None
    return local.date() if local.tzinfo is not None and local.utcoffset() is not None else None


def relative_activity_fields(text,today):
    """Return exact context, local calendar occasion and reported polarity."""
    if len(text)>MAX_REPORT_CHARS or any(c in text for c in "\r\n\t"):
        return None
    cleaned=text.strip().replace("’","'")
    match=_FRONT.fullmatch(cleaned) or _BACK.fullmatch(cleaned)
    if match is None:
        return None
    activity=" ".join(match["activity"].lower().split())
    if not 2<=len(activity)<=64 or _UNSAFE_ACTIVITY.search(activity):
        return None
    when=match["when"].lower()
    if when=="today":
        days=0
    elif when=="yesterday":
        days=1
    else:
        word=when.split()[0]
        days=int(word) if word.isdigit() else _WORD_DAYS[word]
    return activity,today-timedelta(days=days),match["verb"].lower() in _POSITIVE
