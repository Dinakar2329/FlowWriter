"""Answers with lists, tables and code: how they are read, shown and copied."""
from __future__ import annotations

import os
import random

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from flowwriter.markup import inline, parse
from test_ui_offscreen import flush_ui, qt_app  # noqa: F401

ANSWER = """It returns the **newest** rows of `staff_log`.

### Steps
1. `SELECT *` takes every column.
   - This runs first.
2. It stops.

| id | made_by | rows |
|----|---------|-----:|
| 5 | asha | 1,200 |
| 4 | `a|b` | 8 |

After it:

```sql
SELECT *
    FROM [dbo].[log]
```
Send it by [date] \U0001F600 or [name].

Regards,
Asha"""


@pytest.mark.parametrize("text", ("__init__ and _name_", "COUNT(*) and SUM(*)", "2 ** 3 ** 2", "2*3*4", "*.txt and *.log", "f(*args, **kwargs)", "C:\\_new\\*", "a | b",
                                  "<name> & <b>", "#1 priority", "**open", "`open", "10.5 is more", "-5 degrees", "[date] (soon)", "SELECT a, * FROM b"))
def test_signs_that_are_not_marks_stay(text):
    blocks = parse(text)
    assert [b.kind for b in blocks] == ["text"] and blocks[0].runs == ((text, ""),)


def test_marks_become_looks():
    assert inline("**a `b` c** *d* `**e**`") == (("a ", "bold"), ("b", "code"), (" c", "bold"), (" ", ""), ("d", "italic"), (" ", ""), ("**e**", "code"))
    assert inline("[docs](https://x.y/z) ![p](https://x.y/p.png)") == (("docs (https://x.y/z)", ""), (" ", ""), ("p (https://x.y/p.png)", ""))
    assert [(b.kind, b.level, b.marker) for b in parse("# A\n- b\n  - c\n  more\n\n2) d\n> e\n---")] == [
        ("heading", 1, ""), ("item", 0, "•"), ("item", 1, "•"), ("text", 1, ""), ("blank", 0, ""), ("item", 0, "2)"), ("quote", 0, ""), ("rule", 0, "")]


def test_no_cell_of_an_uneven_table_is_lost():
    table = parse("a | b\n--|--\n1 | 2 | 3\n4")[0]
    assert table.kind == "table" and [["".join(w for w, _ in cell) for cell in row] for row in table.rows] == [["a", "b", ""], ["1", "2", "3"]]
    assert [b.kind for b in parse("| a | b |\n| 1 | 2 |")] == ["text", "text"]             # no line below the names, so no table


def test_code_is_kept_exactly_also_while_it_is_written():
    assert parse("```py\nif x:\n    **y\n\n# z\n```")[0].lines == ("if x:", "    **y", "", "# z")
    assert parse("Look:\n```py\nx = 1")[1].lines == ("x = 1",)


@pytest.fixture
def view(qt_app):
    from flowwriter.answer_view import AnswerText
    made = []

    def make(width=600):
        made.append(AnswerText())
        made[-1].resize(width, 100)
        return made[-1]
    yield make
    for item in made:
        item.deleteLater()
    flush_ui(qt_app)


def marked(answer):
    return [mark.cursor.selectedText() for part in answer.parts for mark in part.extraSelections()]


def test_a_copy_has_no_marks_and_a_table_goes_into_cells(view):
    answer = view()
    answer.show_text(ANSWER)
    assert answer.words() == ("It returns the newest rows of staff_log.\n\nSteps\n1. SELECT * takes every column.\n  - This runs first.\n2. It stops.\n\n"
                              "id\tmade_by\trows\n5\tasha\t1,200\n4\ta|b\t8\n\nAfter it:\n\nSELECT *\n    FROM [dbo].[log]\n\n"
                              "Send it by [date] \U0001F600 or [name].\n\nRegards,\nAsha")
    assert marked(answer) == ["[date]", "[name]"]                       # not the names in the code
    for part in answer.parts:
        part.selectAll()
        copied = part.createMimeDataFromSelection()
        assert copied.text() == part.words() and not copied.hasHtml()


def shape(answer):
    parts = []
    for part in answer.parts:
        block, lines = part.document().begin(), []
        while block.isValid():
            look = block.blockFormat()
            lines.append((block.text(), look.leftMargin(), look.topMargin(), look.lineHeight(), look.alignment(),
                          [(r.start, r.length, r.format.fontWeight()) for r in block.textFormats()]))
            block = block.next()
        parts.append((type(part).__name__, lines, getattr(part, "gaps", None), getattr(part, "_widths", None), part.height()))
    return parts


def test_an_answer_that_grows_ends_up_the_same_as_one_shown_at_once(view):
    pick = random.Random(4)
    for text in (ANSWER, "| a |b|\n|--|--|\n| 1 | 2 |\nmore", "\n\n- a\n\n- b\n\n\n```\nx\n```\n```\ny", "a\n\n---\n\nb\n- c\n- **d**\n1. e\n# f\ng"):
        grown, at = view(), 0
        while at < len(text):
            at = min(len(text), at + pick.randint(1, 9))
            grown.show_text(text[:at])
            once = view()
            once.show_text(text[:at])
            assert shape(grown) == shape(once), text[:at]


def test_sections_are_equally_far_apart_however_the_model_spaced_them(view):
    heights = []
    for text in ("Text\n- a\n- b\n# Head\nMore", "Text\n\n- a\n\n- b\n\n\n# Head\n\nMore"):
        answer = view()
        answer.show_text(text)
        heights.append(answer.parts[0].height())
    assert heights[0] == heights[1]


def test_a_very_large_table_scrolls_in_its_box_and_the_words_around_it_do_not(view, qt_app):
    from PySide6.QtCore import Qt
    from flowwriter.answer_view import TALLEST
    row = "|" + "|".join(f"value {n}" for n in range(25)) + "|\n"
    answer = view(700)
    answer.show_text("Before.\n\n" + row + "|" + "--|" * 25 + "\n" + row * 40 + "\nAfter. " + "word " * 60 + "\n\n```\n" + "c" * 400 + "\n```")
    answer.show()
    flush_ui(qt_app)
    before, table, after, code = answer.parts
    assert table.width() == code.width() == before.width() == after.width() == 700
    assert table.height() <= TALLEST + 20 and table.verticalScrollBar().maximum() > 0 and table.horizontalScrollBar().maximum() > 1000
    assert code.horizontalScrollBar().maximum() > 0 and after.horizontalScrollBar().maximum() == 0
    table.setFocus()
    answer._restyle()                                                   # another theme writes everything again
    flush_ui(qt_app)
    assert [bar.value() for box in (table, code) for bar in (box.horizontalScrollBar(), box.verticalScrollBar())] == [0, 0, 0, 0]
    layout = table.document().documentLayout()
    cell = layout.blockBoundingRect(table.table.cellAt(1, 24).firstCursorPosition().block())
    assert cell.height() < 30                                           # its words are not broken to make it fit
    table.verticalScrollBar().setValue(200)
    assert not table.grab().isNull()                                    # paints the names of the columns over the rows
    answer.resize(500, answer.height())
    flush_ui(qt_app)
    assert table.width() == code.width() == 500 and answer.minimumSizeHint().width() == 0
    answer.hide()


def test_a_small_table_is_as_small_as_its_words_and_has_no_scroll_bars(view, qt_app):
    from PySide6.QtCore import Qt
    answer = view(700)
    answer.show_text("| a | b |\n|--|--|\n| 1 | " + "some words " * 40 + "|")
    table = answer.parts[0]
    assert table.width() <= 420 and table.horizontalScrollBarPolicy() == table.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff


def test_a_selection_stays_while_the_answer_grows(view):
    answer = view()
    answer.show_text("One two three.\n\nMore")
    text = answer.parts[0]
    cursor = text.textCursor()
    cursor.setPosition(4)
    cursor.setPosition(7, cursor.MoveMode.KeepAnchor)
    text.setTextCursor(cursor)
    answer.show_text("One two three.\n\nMore and more\n\n- end")
    assert text.textCursor().selectedText() == "two"
