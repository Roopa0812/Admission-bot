"""Which language should the answer be in? (Phase 10, step 1)

Only two answer languages exist: Hindi ("hi") and English ("en", the default).

The check is by SCRIPT, not by a model: a question counts as Hindi when it is mostly written in
Devanagari letters. Hindi written in English letters ("fees kitni hai") and Tamil questions get
English answers, on purpose. Pure functions, no network, no logging of the question.
"""

HINDI = "hi"
ENGLISH = "en"

_DEVANAGARI = range(0x0900, 0x0980)
_NOT_LETTERS = frozenset(range(0x0964, 0x0970))  # danda marks and Devanagari digits


def _is_devanagari_letter(ch: str) -> bool:
    code = ord(ch)
    return code in _DEVANAGARI and code not in _NOT_LETTERS


def detect_language(text: str) -> str:
    """'hi' when Devanagari letters (and vowel signs) outnumber English letters, else 'en'."""
    devanagari = latin = 0
    for ch in text or "":
        if _is_devanagari_letter(ch):
            devanagari += 1
        elif ch.isascii() and ch.isalpha():
            latin += 1
    return HINDI if devanagari >= 3 and devanagari >= latin else ENGLISH
