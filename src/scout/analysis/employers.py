"""One definition of "the same employer", shared by dedupe and the demand statistics.

Legal suffixes are removed only from the end of a name ("Oracle Corporation" -> "Oracle",
"Acme, L.L.C." -> "Acme"), so words that merely contain them ("Costco", "Cognizant") are untouched.
"""

from __future__ import annotations

import re

UNDISCLOSED = "Undisclosed"
LEGAL_SUFFIXES = frozenset({
    "inc", "incorporated", "llc", "llp", "lp", "ltd", "limited", "corp", "corporation", "co", "company",
    "plc", "gmbh", "ag", "sa", "bv", "nv", "pte", "pvt", "private",
})
_KEY_JUNK = re.compile(r"[^\w\s&]")


def _suffix_token(word: str) -> str:
    return word.strip(".,;:()").replace(".", "").lower()


def clean_company(name: str | None) -> str:
    """Display name with trailing legal suffixes removed; "Undisclosed" for blanks."""
    if not name or not name.strip():
        return UNDISCLOSED
    words = name.replace(",", " , ").split()
    while len(words) > 1 and (words[-1] == "," or _suffix_token(words[-1]) in LEGAL_SUFFIXES):
        words.pop()
    cleaned = " ".join(words).replace(" ,", ",").strip(" ,.-")
    return cleaned or name.strip()


def company_key(name: str | None) -> str:
    """Comparison key: cleaned name, case-folded, punctuation removed ("Ernst & Young" keeps its &)."""
    return " ".join(_KEY_JUNK.sub(" ", clean_company(name).casefold()).split())


def is_disclosed(name: str | None) -> bool:
    return bool(name and name.strip())
