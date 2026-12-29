"""Splits a message for Rephrase. Qt-free.

A small local model that gets a long message at once drops points, swaps who does what and adds a sign-off.
One paragraph at a time it keeps to the text. Lines that must stay exact, such as a search query, never reach it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_EXACT = r"query|search|keywords?|title|listing|product|item|link|url|path|sku|asin|ids?|command"
_LABEL = re.compile(rf"[ \t]*(?P<label>(?:[\w#/&-]+ ){{0,3}}?(?:{_EXACT})(?: (?:text|name|no|number|id|url|link|path))?)"
                    r"[ \t]*:[ \t]*(?P<value>\S.*)", re.I)
_LINK = re.compile(r"\s*(?:https?://|www\.)\S+\s*", re.I)
FEW_WORDS = 6           # a greeting or "Thanks" alone gives the model nothing to go by, so it joins its neighbour
MANY, LONGER = 8, 60    # a long text goes in larger pieces, so it does not become dozens of requests


@dataclass(frozen=True)
class Piece:
    text: str
    send: bool          # False: copy it as it is
    gap: str = ""       # what stands between the piece before and this one


def _label(word: str) -> str:
    """Tidy a label typed in a hurry ("USer"), but leave "User", "user" and "ID" alone."""
    return word if re.fullmatch(r"[A-Z]?[a-z]*|[A-Z]+|.*[^A-Za-z].*", word) else word.capitalize()


def _exact(line: str) -> str | None:
    if _LINK.fullmatch(line):
        return line.strip()
    found = _LABEL.fullmatch(line)
    return found and f"{' '.join(map(_label, found['label'].split()))}: {found['value'].rstrip()}"


def pieces(text: str) -> list[Piece]:
    found: list[Piece] = []
    gap = ""
    for line in text.strip().splitlines():
        if not line.strip():
            gap = "\n\n"
            continue
        exact = _exact(line)
        if exact:
            found.append(Piece(exact, False, gap))
        elif gap == "\n" and found[-1].send:
            found[-1] = Piece(f"{found[-1].text}\n{line}", True, found[-1].gap)
        else:
            found.append(Piece(line, True, gap))
        gap = "\n"
    enough = LONGER if sum(p.send for p in found) > MANY else FEW_WORDS
    joined: list[Piece] = []
    for piece in found:
        before = joined[-1] if joined else None
        if before and before.send and piece.send and (
                len(before.text.split()) < enough or len(piece.text.split()) < FEW_WORDS):
            joined[-1] = Piece(before.text + piece.gap + piece.text, True, before.gap)
        else:
            joined.append(piece)
    return joined
