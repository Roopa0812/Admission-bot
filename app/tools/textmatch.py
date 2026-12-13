"""Whole-word matching shared by the keyword rules and the evidence check.

Plain `word in text` finds "ece" inside "necessary" and "mech" inside "mechanism", which turns an
innocent question into a confident wrong tool call. Here a word must start at a word boundary and,
unless it ends with `*` (prefix match: "counsel*" finds counselling), also end at one.
Words written in Tamil or Hindi scripts are matched as plain substrings by the callers, because
those scripts glue suffixes onto words and have no spaces to rely on.
"""

import difflib
import re
import unicodedata
from functools import lru_cache


def norm(text: str) -> str:
    """Lower-case, NFC-normalised, single spaces."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "").lower()).strip()


@lru_cache(maxsize=1024)
def _pattern(word: str) -> re.Pattern:
    prefix = word.endswith("*")
    core = re.escape(word.rstrip("*"))
    return re.compile(rf"(?<![a-z0-9]){core}" + ("" if prefix else r"(?![a-z0-9])"))


def has_word(text: str, word: str) -> bool:
    """`text` must already be normalised with norm()."""
    return _pattern(word).search(text) is not None


def has_any(text: str, words) -> bool:
    return any(has_word(text, w) for w in words)


def first_match(text: str, pairs):
    """Value of the first (word, value) pair whose word occurs in text, else None."""
    return next((value for word, value in pairs if has_word(text, word)), None)


# Typos of the words the rules depend on ("hostle", "dubble"). Only this short list is corrected,
# only for words of 6+ letters and only for a close match, so ordinary words are left alone.
_TYPO_VOCAB = ("hostel", "double", "triple", "single", "tuition", "counselling", "entrance",
               "orientation", "deadline", "intake", "scholarship", "refund")
_TOKEN = re.compile(r"[a-z]{6,}")


def fix_typos(text: str) -> str:
    """`text` must already be normalised with norm()."""

    def fix(m: re.Match) -> str:
        word = m.group(0)
        if word in _TYPO_VOCAB:
            return word
        close = difflib.get_close_matches(word, _TYPO_VOCAB, n=1, cutoff=0.8)
        return close[0] if close else word

    return _TOKEN.sub(fix, text)


def distinct_values(text: str, pairs) -> set:
    """All different values whose word occurs in text. A matched word is blanked out first, so
    "m.tech cse (ai)" counts as one programme, not as M.Tech and CSE."""
    found = set()
    for word, value in pairs:
        pat = _pattern(word)
        if pat.search(text):
            found.add(value)
            text = pat.sub(" ", text)
    return found
