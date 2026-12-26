"""Guided replies: what a message asks, and a draft made from the user's own short note. No Qt here.

A small local model that writes an answer with the message in view answers for the user ("we made no changes").
So the answer comes from the note alone. The model sees the message only to write one line of thanks, and code checks
that line. Code also finds the questions and writes the greeting, the gaps and the sign-off.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable

# For a note that says how to answer. Any other note is only corrected, with the tested Rephrase instruction.
NOTE_PROMPT = (
    "You turn a person's short note into the sentences of a work message they will send.\n"
    "- Correct the grammar and spelling and write full sentences. Keep the person's own words where they are fine.\n"
    "- Say only what the note says. Never add facts, reasons, promises, questions or offers.\n"
    "- Keep every name, number, date and time exactly as in the note.\n"
    "- If the note says how or what to answer, such as \"say no politely\", do that.\n"
    "- Write no greeting and no sign-off. Return only the sentences."
)
NOTE_EXAMPLES = (
    ("chairs come monday, lift still broken", "The chairs will come on Monday. The lift is still broken."),
    ("tell them politely i cant come, busy", "I'm sorry, but I can't come because I'm busy."),
    ("say no politely", "I'm sorry, but that is not possible."),       # without it, the model once wrote "No problem."
    ("say no, no budget", "I'm sorry, but that is not possible because there is no budget."),
    ("ok fine. ask to share the floor plan", "That is fine. Could you please share the floor plan?"),
)
THANKS_PROMPT = (
    "You get a work message that a person received. Write the one sentence that opens their reply: it thanks the sender for "
    "what they sent, shared, told or raised, and names it.\n"
    "- Start with \"Thank you for\". At most 18 words.\n"
    "- Use only what the message says. Never answer it, agree, promise, or say what happens next.\n"
    "- Return only that sentence."
)
THANKS_EXAMPLES = (
    ("Please find the updated floor plan attached. Call me if anything is unclear.", "Thank you for sharing the updated floor plan."),
    ("The chairs arrive on Monday. Can someone open the gate at 8, and who will sign the bill?", "Thank you for letting me know about the chairs."),
    ("The lift stopped again this morning. When did your team last service it?", "Thank you for telling me about the lift."),
    ("Can we borrow your meeting room for the whole week?", "Thank you for your message about the meeting room."),
    ("I have finished painting block A and the photos are in the folder.", "Thank you for the update on block A."),
)
CHECK_PROMPT = (
    "You get one question or request and a reply. Does the reply answer exactly this question, or agree to or refuse exactly this request? "
    "If the reply is about something else, or answers only another part, say no. Answer with one word: yes or no."
)

# Measured with qwen2.5vl: these examples cut the answers it missed from 10 to 3 of 27. The replies are only yes or no,
# so nothing can leak from them into a draft.
CHECK_EXAMPLES = (
    ("Can we get four chairs, or is it too late?", "Four chairs are fine.", "yes"),
    ("Who has the key?", "Four chairs are fine.", "no"),
    ("When is the paint coming?", "Block A was painted today, block B on Friday.", "yes"),
    ("Did you test the lift?", "The floor plan will be sent tomorrow.", "no"),
    ("Please send the floor plan.", "I'll send it tomorrow.", "yes"),
    ("Is the gate open on Sunday?", "I'll ask the guard.", "no"),
    ("Can you come to the site at 9?", "I'm busy then.", "yes"),
    ("How many chairs are there?", "The chairs are new.", "no"),
)
MOST_READ = 3000        # characters of a message that are read for the line of thanks
GAP = re.compile(r"\[[^\[\]\n]{2,80}\]")         # something to fill in, also in chat answers

_WORDS = {word: str(number) for number, word in enumerate(
    "two three four five six seven eight nine ten eleven twelve".split(), 2)}
_HOW = re.compile(r"\b(politely|say|tell|ask|refuse|decline|reject|accept|apologi[sz]e|thank (him|her|them))\b", re.I)
# How to write, not what to say: "keep it professional". Left in the note, it ended up in the draft.
_LOOK = r"(?:professional(?:ly)?|formal(?:ly)?|informal|polite(?:ly)?|friendly|short|brief|concise|crisp)"
_LOOKS = rf"(?:(?:very|more|a bit|little)\s+)*{_LOOK}(?:(?:\s*,\s*|\s+)(?:(?:and|but|very|more)\s+)*{_LOOK})*"
_AFTER = r"(?:\s+(?:in\s+)?(?:tone|way|manner|language|style|reply|answer|e-?mail|mail|message|please|pls|as possible))*"
_KEEP_IT = r"(?:keep|make|write)\s+(?:it|this|that|(?:the\s+)?(?:reply|answer|e-?mail|mail|message|tone|language))\s+(?:sound\s+|look\s+|in\s+)?(?:an?\s+)?"
_STYLE = re.compile(rf"(?:(?:^|[/,.;|(]|\s-)\s*(?:(?:and|but|also|please|pls|just)\s+)*(?:{_KEEP_IT}|(?:be|sound|reply|answer|write|respond)\s+(?:in\s+)?(?:an?\s+)?|(?:in|with|use)\s+(?:an?\s+)?)?"
                    rf"|\s+(?:(?:and|but|also|please|pls|just)\s+)*{_KEEP_IT}){_LOOKS}{_AFTER}\s*(?=$|[/,.;|)!])", re.I)
# Short notes leave out "I", and the model then turned "and get back after the review" into "please get back to me".
_START = r"(?P<start>^|[.,;!]\s*)(?P<lead>(?:(?:ok|okay|yes|no|sorry|and|but|so)\s+)*)"
_YOU_HEAR = r"(?:get back(?! to (?:me|us)\b)(?: to (?:you|u)\b)?|(?:update|tell|inform) (?:you|u)\b|let (?:you|u) know\b|keep (?:you|u) (?:posted|updated|informed)\b)"
_WHO = tuple((re.compile(before, re.I), after) for before, after in (
    (rf"(?P<start>\band )(?P<lead>)(?P<said>{_YOU_HEAR})", "will {}"),
    (rf"{_START}(?P<said>{_YOU_HEAR})", "I will {}"),
    (_START + r"(?P<said>will(?! (?:you|u|we|i|he|she|it|they|the|this|that|there|your|my|our)\b)|need|received|got|sent|shared|checked|"
              r"(?:can'?t|cannot|can not|could ?n'?t|could not)(?! (?:you|u|we|it|the)\b)|(?:did not|didn'?t) (?:receive|get|see|find|change))\b", "I {}"),
    (_START + r"(?P<said>not received)\b", "I have {}"),
    (_START + r"(?P<said>not sure|not aware|busy|waiting|checking|working on)\b", "I am {}"),
    (_START + r"(?:in|on) (?P<said>leave)\b", "I am on {}"),
))
_SHORT = re.compile(r"\b(short|brief|concise|crisp)\b", re.I)
_GREETING = re.compile(r"\s*(hi|hello|hey|dear|good (?:morning|afternoon|evening))\b[ ,]*([^\n,!.:?]{0,40})[,!.:-]*\s*$", re.I)
# The same on one line with the text, as in chat apps: "Hi Arun, can you ...", "hi all please ...".
_INLINE = re.compile(r"(?i:hi|hello|hey|dear|good (?:morning|afternoon|evening))\b(?:[ ,]+(?P<name>[A-Z][\w'’-]*(?: [A-Z][\w'’-]*)?|(?i:all|team|everyone|bro|sir|madam))"
                     r"(?=[ ,!.:-]))?[ ,!.:-]+(?=\w)")
_CLOSING = re.compile(r"\s*((?:best |kind |warm |many )?(?:regards|wishes|thanks)|thank you|thanks (?:and|&) regards|cheers|sincerely|"
                      r"yours (?:sincerely|faithfully|truly))\b[ ,.!-]*(.*)$", re.I)
_EARLIER = re.compile(r"^ ?(-{3,} ?(original|forwarded) message|_{10,} ?$|on .{6,120} wrote: ?$|from: .+\n+ ?(sent|date|to|subject|cc):)", re.I | re.M)
_NOT_ONE_PERSON = re.compile(r"\b(all|team|everyone|everybody|folks|guys|there|sir|madam|support|colleagues?|desk|department|group|both|"
                             r"morning|afternoon|evening)\b", re.I)
_VERBS = (r"send|share|confirm|check|update|provide|review|approve|call|reply|respond|complete|submit|arrange|schedule|book|fix|"
          r"tell|let|give|look into|find out|add|remove|sign|attach|forward|join|clarify|explain|advise|ensure|make sure")
_ASKS = re.compile(rf"\?|\b(please|pls|plz|kindly)\b|\b(can|could|will|would) (you|u|we)\b|\blet (me|us) know\b|"
                   rf"\b(want|need|like|have) to know\b|\bawaiting your\b|^(and |also |then )*({_VERBS})\b", re.I)
# Polite phrases that look like a request but ask for nothing.
_COURTESY = re.compile(r"\b(find|see|refer to)\b.*\b(attach\w*|enclosed|below|herewith)\b|\b(please|pls|kindly) (note|be (informed|advised|aware))\b|\bfeel free\b|\bhesitate\b|"
                       r"\b(let (me|us) know|reach( out)?|contact|get in touch|get back|call|write|revert|connect)\b.*\b(if|in case|should|for)\b.*\b(any|anything|further|questions?|clarifications?|doubts?)\b", re.I)
_REQUESTS = re.compile(rf",?\s+(?:and|then|so)\s+(?=(?:(?:please|pls|kindly|also)\s+)*(?:{_VERBS})\b)", re.I)
_NEEDS = re.compile(r"\b(i|we|they) (also )?(need|require|expect|must have)\b", re.I)
_THANKS = re.compile(r"\s*(thanks|thank you)\b", re.I)
_PARTS = re.compile(r",?\s+and\s+(?:also\s+)?(?=(?:who|when|where|why|how|what|which|whether|if|can|could|do|does|did|is|are|will)\b)", re.I)
_STARTERS = frozenset("I We The This That It Can Could Will Would Please Is Are Was Were Do Does Did Has Have Any What When Where Who Why How".split())
_YES_NO = re.compile(r"\W*((and|also|so|then|or)\s+)*(is|are|was|were|do|does|did|has|have|had|can|could|will|would|should|may|any)\b", re.I)


@dataclass(frozen=True)
class Incoming:
    """A message the user received."""
    sender: str             # who wrote it; empty when that is not clear
    reader: str             # the one person it greets; empty when it greets nobody or a group
    formal: bool            # has a greeting or a sign-off, so the reply gets them too
    asks: tuple[str, ...]   # its questions and requests, in the sender's own words
    text: str = ""          # what it says, without greeting and sign-off


def _newest(text: str) -> str:
    """The message without the earlier ones quoted below it, and without empty lines and extra spaces."""
    text = "\n".join(line for line in (" ".join(raw.split()) for raw in text.splitlines()) if line)
    return next((text[:mark.start()] for mark in _EARLIER.finditer(text) if mark.start()), text)


def _name(text: str) -> str:
    """A person or team name, or nothing if the words do not look like one."""
    words = text.strip(" ,.!-*").split()
    if not 1 <= len(words) <= 3 or not all(re.fullmatch(r"[^\W\d_][\w.'’-]*", w) for w in words) or not words[0][0].isupper():
        return ""
    return " ".join(words)


def _sentences(lines: list[str]) -> list[str]:
    found = []
    for line in lines:
        line = re.sub(r"^\s*(?:[-*•>]|\d+[.)])\s+", "", line).strip()
        found += [s for s in re.split(r"(?<=[.?!])\s+(?=\S)", line) if len(s.split()) > 1]
    return found


def _asks(sentence: str) -> bool:
    """Whether it wants something. "Please find the file attached" does not; "... attached and confirm the total" does."""
    if "?" in sentence:
        return True
    return any(_ASKS.search(part) and not _COURTESY.search(part) for part in _REQUESTS.split(sentence))


def _split(sentence: str) -> list[str]:
    """Two questions in one sentence, as two."""
    if "?" not in sentence:
        return [sentence]
    parts = _PARTS.split(sentence)
    if len(parts) == 1 or any(len(p.split()) < 3 for p in parts):
        return [sentence]
    return [p[0].upper() + p[1:].rstrip(" ,") + ("" if p.rstrip().endswith("?") else "?") for p in parts]


def read(text: str) -> Incoming:
    lines = _newest(text).splitlines()
    sender = reader = ""
    formal = False
    if lines and (greeting := _GREETING.match(lines[0])) and not _ASKS.search(greeting[2]):
        formal = True
        if not _NOT_ONE_PERSON.search(greeting[2]):
            reader = _name(greeting[2])
        lines = lines[1:]
    elif lines and (greeting := _INLINE.match(lines[0])) and len(lines[0]) > greeting.end():
        name, cut = greeting["name"] or "", greeting.end()
        if name.split(" ")[0] in _STARTERS:             # "Hi Can you ...": that was no name
            name, cut = "", greeting.start("name")
        reader = "" if _NOT_ONE_PERSON.search(name) or name.lower() == "bro" else _name(name)
        lines[0] = lines[0][cut:]
    for index in range(len(lines) - 1, max(-1, len(lines) - 9), -1):       # a signature can have several lines
        closing = _CLOSING.match(lines[index])
        if closing and (_name(closing[2]) or not closing[2].strip()):
            formal = True
            after = lines[index + 1:]
            sender = _name(closing[2]) or (_name(after[0]) if after else "")
            lines = lines[:index]
            break
    else:
        if len(lines) > 1 and (name := _name(lines[-1])) and not re.search(r"[?!]$", lines[-1]):
            sender, lines = name, lines[:-1]
    sentences = [s for s in _sentences(lines) if not _THANKS.match(s) or "?" in s]
    asks = [s for s in sentences if _asks(s)] or [s for s in sentences if _NEEDS.search(s) and not _COURTESY.search(s)]
    return Incoming(sender, reader, formal, tuple(dict.fromkeys(part for s in asks for part in _split(s))), "\n".join(lines))


def split_note(note: str) -> tuple[str, bool]:
    """What the note says without how to write it, and whether the reply should be short."""
    note, short = " ".join(note.split()), False
    while found := _STYLE.search(note):
        short = short or _SHORT.search(found[0]) is not None
        note = (note[:found.start()] + note[found.end():]).strip(" /,;|-()")
    return ("" if not re.search(r"\w", note) else note), short


def gap(ask: str) -> str:
    """What to fill in for a question that the note does not answer."""
    if "?" not in ask:
        return "[your answer]"
    if _YES_NO.match(ask):
        return "[yes or no]"
    kinds = [name for word, name in (("when|what time|what date", "date or time"), ("who", "name"), ("how many|how much", "number"))
             if re.search(rf"\b({word})\b", ask, re.I)]
    return f"[{kinds[0]}]" if len(kinds) == 1 else "[your answer]"


def assemble(message: Incoming, body: str, unanswered: list[str]) -> str:
    """The draft. Questions that are still open are repeated with a gap behind them."""
    parts = [body.strip(), "\n".join(f"{ask} {gap(ask)}" for ask in unanswered)]
    if not any(parts):
        parts = ["[your answer]"]
    if message.formal:
        first = message.sender if _NOT_ONE_PERSON.search(message.sender) else message.sender.split(" ")[0]
        parts = [f"Hi {first}," if first else "Hi,", *parts, f"Regards,\n{message.reader or '[Your name]'}"]
    return "\n\n".join(part for part in parts if part)


def note_messages(note: str) -> list[dict]:
    sent = [{"role": "system", "content": NOTE_PROMPT}]
    for before, after in NOTE_EXAMPLES:
        sent += [{"role": "user", "content": f"Note: {before}"}, {"role": "assistant", "content": after}]
    return [*sent, {"role": "user", "content": f"Note: {note}"}]


def with_subject(note: str) -> str:
    """The note with the "I" that a hurried writer leaves out: "will check" becomes "I will check"."""
    for left_out, said in _WHO:
        note = left_out.sub(lambda m: m["start"] + m["lead"] + said.format(re.sub(r"^(get back)$", r"\1 to you", m["said"], flags=re.I)), note)
    return note


def thanks_messages(text: str) -> list[dict]:
    sent = [{"role": "system", "content": THANKS_PROMPT}]
    for before, after in THANKS_EXAMPLES:
        sent += [{"role": "user", "content": f"Message:\n{before}"}, {"role": "assistant", "content": after}]
    return [*sent, {"role": "user", "content": f"Message:\n{text}"}]


def safe_thanks(line: str, text: str) -> str:
    """The line of thanks, or nothing if it says more than thanks or holds a number or name that the message does not."""
    line = " ".join(line.split()).strip('"')
    known = {word.lower() for word in re.findall(r"\w+", text)}
    fine = (re.fullmatch(r"Thank you for [^.!?]+\.", line) and len(line.split()) <= 24
            and not re.search(r"\b(will|shall|would|can|could|must|should)\b|['’]ll\b", line)
            and set(_numbers(line)) <= set(_numbers(text))
            and all(word.lower() in known for word in re.findall(r"\b[A-Z]\w+", line[len("Thank"):])))
    return line if fine else ""


def check_messages(ask: str, body: str) -> list[dict]:
    sent = [{"role": "system", "content": CHECK_PROMPT}]
    for question, answer, verdict in CHECK_EXAMPLES:
        sent += [{"role": "user", "content": f"Question or request: {question}\n\nReply: {answer}"}, {"role": "assistant", "content": verdict}]
    return [*sent, {"role": "user", "content": f"Question or request: {ask}\n\nReply: {body}"}]


def draft(message: Incoming, note: str, correct: Callable[[str], str], ask_model: Callable[[list[dict]], str],
          on_body: Callable[[str], None] | None = None) -> str:
    """The whole draft. `correct` fixes the English of a text; `ask_model` answers a conversation.

    Without a note every question becomes a gap. A chat message without greeting or sign-off gets no thanks.
    """
    note, short = split_note(note)
    opening = ""
    if message.formal and not short and not re.search(r"\bthank", note, re.I) and message.text.strip():
        text = message.text[:MOST_READ]
        opening = safe_thanks(ask_model(thanks_messages(text)), text)
    if not note:
        body = opening if message.asks or not opening else f"{opening} [your answer]"
        return assemble(message, body, list(message.asks))
    note = with_subject(note)
    how = _HOW.search(note)
    body = (ask_model(note_messages(note)) if how else correct(note)).strip()
    if _numbers(body) != _numbers(note):    # a changed date or amount is worse than plain English
        body = "" if how else ask_model(note_messages(note)).strip()
        if _numbers(body) != _numbers(note):
            body = note[0].upper() + note[1:] + ("" if note[-1] in ".!?" else ".")
    if on_body:
        on_body(assemble(message, f"{opening} {body}".strip(), []))
    asks = list(message.asks)
    # "Yes, ..." answers the first question if that is one for yes or no, and a bare "yes" nothing after it.
    if asks and re.match(r"(yes|no|ok|okay|sure)\b([,.!]|$)", body, re.I) and (_YES_NO.match(asks[0]) or "?" not in asks[0]):
        asks.pop(0)
    if not re.fullmatch(r"(yes|no|ok|okay|sure)\W*", note, re.I):
        asks = [ask for ask in asks if not _yes(ask_model(check_messages(ask, body)))]
    return assemble(message, f"{opening} {body}".strip(), asks)


def _numbers(text: str) -> list[str]:
    """The numbers in a text. "One" is left out, because it is mostly not a number ("the one on the left")."""
    words = [_WORDS.get(word, word) for word in re.findall(r"\d+|[a-z]+", text.lower())]
    return sorted(word for word in words if word.isdigit() and word != "1")


def _yes(answer: str) -> bool:
    """Anything unclear counts as not answered: a gap too many is better than a question that is quietly dropped."""
    return re.match(r"\W*yes\b", answer, re.I) is not None
