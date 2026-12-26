"""Reads the Markdown that models write: lists, tables, code, headings and bold. No Qt here.

Only marks that are surely marks are taken out. `__init__`, `COUNT(*)` and `2 ** 3` stay as they are written,
because an answer about code must not lose a sign. Every line stays a line, so a sign-off is not joined to the name.
"""
from __future__ import annotations

from typing import NamedTuple
import re

Run = tuple[str, str]               # words and how they look: "", "bold", "italic" or "code"


class Block(NamedTuple):
    kind: str                       # text, blank, heading, item, quote, rule, code or table
    runs: tuple[Run, ...] = ()
    level: int = 0                  # how deep a list item is, or how large a heading is
    marker: str = ""                # "•" or "1."
    lines: tuple[str, ...] = ()     # of code
    rows: tuple[tuple[tuple[Run, ...], ...], ...] = ()      # of a table; the first one names the columns
    right: tuple[bool, ...] = ()    # which columns end at the right, as numbers do


_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})([^`]*)$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")
_RULE = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")
_ITEM = re.compile(r"^(\s*)([-*•]|\d{1,3}[.)])\s+(\S.*)$")
_QUOTE = re.compile(r"^ {0,3}>\s?(.*)$")
_DIVIDER = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
_INLINE = re.compile(r"(?P<tick>`+)(?P<code>[^`\n]+)(?P=tick)(?!`)"
                     r"|\*\*(?=[^\s*])(?P<bold>[^\n]+?)(?<=[^\s*])\*\*(?!\*)"
                     r"|(?<![\w*])\*(?P<italic>\w(?:[^*\n]*[\w.!?,:;)])?)\*(?![\w*])"
                     r"|!?\[(?P<label>[^\]\n]+)\]\((?P<link>https?://[^\s)]+)\)")


def inline(text: str) -> tuple[Run, ...]:
    runs, end = [], 0
    for found in _INLINE.finditer(text):
        runs.append((text[end:found.start()], ""))
        end = found.end()
        if found["code"]:
            runs.append((found["code"], "code"))
        elif found["bold"]:
            runs += [(words, look or "bold") for words, look in inline(found["bold"])]
        elif found["italic"]:
            runs.append((found["italic"], "italic"))
        else:                       # the address is shown too: a model can make one up
            label, link = found["label"], found["link"]
            runs.append((link if label == link else f"{label} ({link})", ""))
    runs.append((text[end:], ""))
    return tuple(run for run in runs if run[0])


def _cells(line: str) -> list[str]:
    """The cells of a row. A | inside `code`, or written as \\|, does not end one."""
    line = line.strip()
    parts = [part.replace("\0", "|").strip() for part in
             re.sub(r"`[^`]*`", lambda m: m[0].replace("|", "\0"), line.replace("\\|", "\0")).split("|")]
    if line.startswith("|"):
        parts = parts[1:]
    if len(parts) > 1 and not parts[-1]:
        parts = parts[:-1]
    return [re.sub(r"\s*<br\s*/?>\s*", "\u2028", part, flags=re.I) for part in parts]


def _table(lines: list[str]) -> Block:
    rows = [_cells(line) for line in (lines[0], *lines[2:])]
    width = max(map(len, rows))     # a row can be too long or too short; no cell is dropped
    marks = _cells(lines[1])
    return Block("table", rows=tuple(tuple(inline(cell) for cell in row + [""] * (width - len(row))) for row in rows),
                 right=tuple(i < len(marks) and marks[i].endswith(":") and not marks[i].startswith(":") for i in range(width)))


def parse(text: str) -> list[Block]:
    lines, blocks, at, in_item = text.split("\n"), [], 0, False
    while at < len(lines):
        line = lines[at]
        at += 1
        if fence := _FENCE.match(line):
            code = []
            while at < len(lines) and not (lines[at].strip().startswith(fence[2]) and not lines[at].strip(" `~")):
                code.append(lines[at][min(len(fence[1]), len(lines[at]) - len(lines[at].lstrip())):])
                at += 1
            at += 1                 # the closing line; it is missing while the answer is still being written
            if code:
                blocks.append(Block("code", lines=tuple(code)))
        elif "|" in line and at < len(lines) and "|" in lines[at] and _DIVIDER.match(lines[at]) and len(_cells(line)) == len(_cells(lines[at])):
            first = at - 1
            at += 1
            while at < len(lines) and "|" in lines[at]:
                at += 1
            blocks.append(_table(lines[first:at]))
        elif not line.strip():
            blocks.append(Block("blank"))
            continue                # an item can go on after an empty line
        elif heading := _HEADING.match(line):
            blocks.append(Block("heading", inline(heading[2]), len(heading[1])))
        elif _RULE.match(line):
            blocks.append(Block("rule"))
        elif item := _ITEM.match(line):
            marker = item[2] if item[2][0].isdigit() else "•"
            blocks.append(Block("item", inline(item[3].rstrip()), min(4, len(item[1].expandtabs(4)) // 2), marker))
            in_item = True
            continue
        elif quote := _QUOTE.match(line):
            blocks.append(Block("quote", inline(quote[1])))
        else:
            deep = len(line) - len(line.lstrip())
            blocks.append(Block("text", inline(line.strip() if in_item else line.rstrip()), min(4, 1 + (deep - 2) // 2) if in_item and deep >= 2 else 0))
            in_item = in_item and deep >= 2
            continue
        in_item = False
    return blocks
