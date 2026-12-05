"""Parser for the supported JQL subset.

Grammar:
    query   := [expr] ["ORDER BY" field [ASC|DESC] ("," field [ASC|DESC])*]
    expr    := term ("OR" term)*   (OR only for one field with "=" or "in"; it becomes "in")
    term    := factor ("AND" factor)*
    factor  := "NOT" factor | "(" expr ")" | clause
    clause  := field op value
             | field ("IN" | "NOT IN") "(" value ("," value)* ")"
             | field "IS" ["NOT"] ("EMPTY" | "NULL")
    op      := "=" | "!=" | "~" | "!~"
Anything else raises UnsupportedJql.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .errors import UnsupportedJql

_TOKEN = re.compile(
    r"""\s*(?:
        (?P<esc>\\"(?:(?!\\").)*\\")
      | (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
      | (?P<op>!=|!~|>=|<=|=|~|>|<|\(|\)|,)
      | (?P<word>[A-Za-z0-9_.\-*?]+(?:\(\s*\))?)
    )""",
    re.VERBOSE,
)


@dataclass(frozen=True)
class Value:
    text: str
    kind: str  # "str" | "word" | "func"


@dataclass(frozen=True)
class Clause:
    field: str
    op: str  # "=", "!=", "~", "!~", "in", "not in", "is empty", "is not empty"
    values: tuple[Value, ...] = ()


@dataclass
class Query:
    clauses: list[Clause] = field(default_factory=list)
    order: list[tuple[str, bool]] = field(default_factory=list)  # (field, descending)


def _tokenize(jql: str) -> list[tuple[str, str]]:
    return _tokenize_pos(jql)[0]


def _tokenize_pos(jql: str) -> tuple[list[tuple[str, str]], list[int]]:
    tokens: list[tuple[str, str]] = []
    starts: list[int] = []
    pos = 0
    text = jql.strip()
    if '\\"' in text and text.count('"') == text.count('\\"'):
        text = text.replace('\\"', '"')  # tolerate a client that double-escapes quotes
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if not match or match.end() == pos:
            raise UnsupportedJql(f"JQL syntax error near '{text[pos:pos + 20].strip()}'.")
        starts.append(match.start() + len(text[match.start():match.end()]) - len(text[match.start():match.end()].lstrip()))
        pos = match.end()
        if match.group("esc") is not None:  # \"text\" from a client that escapes some quotes
            tokens.append(("str", match.group("esc")[2:-2]))
        elif match.group("str") is not None:
            raw = match.group("str")
            tokens.append(("str", re.sub(r"\\(.)", r"\1", raw[1:-1])))
        elif match.group("op") is not None:
            tokens.append(("op", match.group("op")))
        else:
            word = re.sub(r"\s+", "", match.group("word"))
            tokens.append(("func" if word.endswith("()") else "word", word))
    return tokens, starts


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], starts: list[int] | None = None):
        self.t = tokens
        self.starts = starts or []
        self.i = 0

    def where(self, index: int) -> str:
        return f"position {self.starts[index] + 1}" if index < len(self.starts) else "the end"

    def peek(self, offset: int = 0) -> tuple[str, str] | None:
        j = self.i + offset
        return self.t[j] if j < len(self.t) else None

    def kw(self, offset: int = 0) -> str:
        tok = self.peek(offset)
        return tok[1].upper() if tok and tok[0] == "word" else ""

    def take(self) -> tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise UnsupportedJql("JQL ended before the clause was complete.")
        self.i += 1
        return tok

    def value(self) -> Value:
        kind, text = self.take()
        if kind == "op":
            raise UnsupportedJql(f"JQL syntax error: unexpected '{text}'.")
        return Value(text, kind)

    def parse(self) -> Query:
        query = Query()
        if self.peek() is not None and not self.at_order():
            query.clauses = _flatten(self.expr())
            if self.peek() == ("op", ")"):
                raise UnsupportedJql(f"JQL has an unbalanced ')' at {self.where(self.i)}.")
            if self.peek() is not None and not self.at_order():
                raise UnsupportedJql("JQL syntax error: expected 'AND' or 'ORDER BY'.")
        if self.kw() == "ORDER":
            self.i += 2
            while True:
                kind, name = self.take()
                if kind != "word":
                    raise UnsupportedJql("JQL syntax error in 'ORDER BY'.")
                desc = False
                if self.kw() in ("ASC", "DESC"):
                    desc = self.take()[1].upper() == "DESC"
                query.order.append((name.lower(), desc))
                if self.peek() == ("op", ","):
                    self.i += 1
                    continue
                break
        if self.peek() is not None:
            raise UnsupportedJql(f"JQL syntax error near '{self.peek()[1]}'.")
        return query

    def at_order(self) -> bool:
        return self.kw() == "ORDER" and self.kw(1) == "BY"

    def expr(self):
        items = [self.term()]
        while self.kw() == "OR":
            self.i += 1
            items.append(self.term())
        return items[0] if len(items) == 1 else ("or", items)

    def term(self):
        items = [self.factor()]
        while self.kw() == "AND":
            self.i += 1
            items.append(self.factor())
        return items[0] if len(items) == 1 else ("and", items)

    def factor(self):
        if self.kw() == "NOT" and self.kw(1) != "IN":
            self.i += 1
            return ("not", self.factor())
        if self.peek() == ("op", "("):
            open_at = self.i
            self.i += 1
            if self.peek() == ("op", ")"):
                raise UnsupportedJql(f"JQL has an empty group at {self.where(open_at)}.")
            node = self.expr()
            if self.peek() != ("op", ")"):
                raise UnsupportedJql(f"JQL has an unbalanced '(' at {self.where(open_at)}.")
            self.i += 1
            return node
        if self.peek() is None:
            raise UnsupportedJql("JQL ended before the clause was complete.")
        return ("clause", self.clause())

    def clause(self) -> Clause:
        kind, name = self.take()
        if kind not in ("word", "str"):
            raise UnsupportedJql(f"JQL syntax error near '{name}'.")
        name = name.lower()
        nxt = self.peek()
        if nxt is None:
            raise UnsupportedJql(f"JQL clause for '{name}' has no operator.")
        if nxt[0] == "op" and nxt[1] in ("=", "!=", "~", "!~"):
            self.i += 1
            return Clause(name, nxt[1], (self.value(),))
        if nxt[0] == "op":
            raise UnsupportedJql(f"JQL operator '{nxt[1]}' is not supported.")
        word = self.kw()
        if word == "NOT" and self.kw(1) == "IN":
            self.i += 2
            return Clause(name, "not in", self.value_list())
        if word == "IN":
            self.i += 1
            return Clause(name, "in", self.value_list())
        if word == "IS":
            self.i += 1
            negate = False
            if self.kw() == "NOT":
                negate = True
                self.i += 1
            if self.kw() not in ("EMPTY", "NULL"):
                raise UnsupportedJql("JQL 'is' needs EMPTY or NULL.")
            self.i += 1
            return Clause(name, "is not empty" if negate else "is empty")
        raise UnsupportedJql(f"JQL operator '{nxt[1]}' is not supported.")

    def value_list(self) -> tuple[Value, ...]:
        if self.peek() and self.peek()[0] == "func":
            return (self.value(),)
        if self.take() != ("op", "("):
            raise UnsupportedJql("JQL syntax error: expected '(' after 'in'.")
        values = [self.value()]
        while self.peek() == ("op", ","):
            self.i += 1
            values.append(self.value())
        if self.take() != ("op", ")"):
            raise UnsupportedJql("JQL syntax error: expected ')'.")
        return tuple(values)


_NEGATE = {"=": "!=", "!=": "=", "in": "not in", "not in": "in", "~": "!~", "!~": "~",
           "is empty": "is not empty", "is not empty": "is empty"}


def render(clause: Clause) -> str:
    """Clause as JQL text, for error messages."""
    def val(v: Value) -> str:
        return f'"{v.text}"' if v.kind == "str" else v.text
    if clause.op in ("is empty", "is not empty"):
        return f"{clause.field} {clause.op.replace('empty', 'EMPTY')}"
    if clause.op in ("in", "not in"):
        return f"{clause.field} {clause.op} ({', '.join(val(v) for v in clause.values)})"
    return f"{clause.field} {clause.op} {val(clause.values[0])}"


def _flatten(node) -> list[Clause]:
    """Reduce the expression tree to a flat AND list of clauses."""
    kind = node[0]
    if kind == "clause":
        return [node[1]]
    if kind == "and":
        return [c for child in node[1] for c in _flatten(child)]
    if kind == "not":
        inner = _flatten(node[1])
        if len(inner) != 1 or inner[0].op not in _NEGATE:
            raise UnsupportedJql("NOT is supported only for one clause that has a negative form "
                                 "(!=, not in, !~, is not EMPTY): " + " AND ".join(render(c) for c in inner))
        return [Clause(inner[0].field, _NEGATE[inner[0].op], inner[0].values)]
    parts = [_flatten(child) for child in node[1]]
    singles = [p[0] for p in parts if len(p) == 1]
    if len(singles) == len(parts) and len({c.field for c in singles}) == 1 \
            and all(c.op in ("=", "in") for c in singles):
        return [Clause(singles[0].field, "in", tuple(v for c in singles for v in c.values))]
    texts = " OR ".join(" AND ".join(render(c) for c in p) for p in parts)
    if len(singles) == len(parts) and len({c.field for c in singles}) == 1:
        raise UnsupportedJql(f"OR is supported only with the operators '=' and 'in' on one field: {texts}")
    raise UnsupportedJql(f"OR between different fields is not supported: {texts}")


def parse_jql(jql: str | None) -> Query:
    return _Parser(*_tokenize_pos(jql or "")).parse()
