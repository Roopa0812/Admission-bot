"""Tokenisation for keyword search.

Works for English, Tamil and Hindi. Python's \\w does NOT treat Indic vowel signs (combining
marks) as word characters, so Hindi/Tamil words would be cut into pieces. We classify characters
with unicodedata instead: letters, combining marks and digits belong to a token.

Numbers such as "1,10,000", "193.5" and "8:30" stay a single token so exact amounts and times
can be matched.
"""

import unicodedata

STOPWORDS = frozenset(
    """a an the and or of to in on at for from by with about is are was were be been am do does did
    i me my we our you your it its this that these those can could should would will shall may
    what which who whom how when where why if as than then there here so not no yes any some
    please tell need want get have has had""".split()
)

_JOINERS = {",", ".", ":"}


def _is_token_char(ch: str) -> bool:
    return unicodedata.category(ch)[0] in ("L", "M", "N")


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    cur: list[str] = []
    s = text.lower()
    n = len(s)
    for i, ch in enumerate(s):
        if _is_token_char(ch):
            cur.append(ch)
        elif ch in _JOINERS and cur and cur[-1].isdigit() and i + 1 < n and s[i + 1].isdigit():
            cur.append(ch)  # keep 1,10,000 / 193.5 / 8:30 together
        elif cur:
            tokens.append("".join(cur))
            cur = []
    if cur:
        tokens.append("".join(cur))
    return tokens


def stem(token: str) -> str:
    """Very light English plural stemming so 'certificates' matches 'certificate'."""
    if not token.isascii() or len(token) <= 3 or token[0].isdigit():
        return token
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if token.endswith("sses"):
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us")):
        return token[:-1]
    return token


def terms(text: str, drop_stopwords: bool = True) -> list[str]:
    """Normalised search terms for a document or a query."""
    toks = tokenize(text)
    if drop_stopwords:
        kept = [t for t in toks if t not in STOPWORDS]
        toks = kept or toks  # a query made only of stopwords still searches something
    return [stem(t) for t in toks]
