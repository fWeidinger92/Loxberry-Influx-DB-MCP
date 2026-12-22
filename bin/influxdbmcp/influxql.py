"""InfluxQL tokenizer, read-only validator and safe quoting helpers.

The validator is one of several independent protection layers:

1. This lexical validator (allow-list of statement types, deny-list of keywords,
   single statement, no comments, no cross-database references, measurement restrictions).
2. The InfluxDB user, which must only hold ``READ`` privileges on one database. The
   service verifies this at runtime (not admin, write denied) and refuses to operate otherwise.
3. Queries are sent via ``GET /query``. InfluxDB 1.x still executes non-read statements on
   GET (with a deprecation warning), so this is *not* relied upon as a security boundary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = [
    "InfluxQLValidationError",
    "Token",
    "ValidatedQuery",
    "tokenize",
    "validate_query",
    "quote_ident",
    "quote_string",
    "quote_regex",
    "MeasurementPolicy",
]


class InfluxQLValidationError(ValueError):
    """Raised when a query is rejected."""


WORD = "word"  # unquoted identifier or keyword
QIDENT = "qident"  # "quoted identifier"
STRING = "string"  # 'string literal'
REGEX = "regex"  # /regex/
NUMBER = "number"  # 12, 1.5, 10m
OP = "op"
PUNCT = "punct"

KEYWORDS = frozenset(
    """ALL ALTER ANALYZE AND ANY AS ASC BEGIN BY CARDINALITY CONTINUOUS CREATE DATABASE
    DATABASES DEFAULT DELETE DESC DESTINATIONS DIAGNOSTICS DISTINCT DROP DURATION END EVERY
    EXACT EXPLAIN FIELD FILL FOR FROM GRANT GRANTS GROUP GROUPS IN INF INSERT INTO KEY KEYS
    KILL LIMIT MEASUREMENT MEASUREMENTS NAME OFFSET ON OR ORDER PASSWORD POLICIES POLICY
    PRIVILEGES QUERIES QUERY READ REPLICATION RESAMPLE RETENTION REVOKE SELECT SERIES SET
    SHARD SHARDS SHOW SLIMIT SOFFSET STATS SUBSCRIPTION SUBSCRIPTIONS TAG TO USER USERS
    VALUES WHERE WITH WRITE""".split()
)

# Keywords that must never appear unquoted anywhere in an accepted query.
FORBIDDEN_KEYWORDS = frozenset(
    """INTO DROP DELETE INSERT CREATE ALTER GRANT REVOKE KILL SET PASSWORD USER USERS
    PRIVILEGES REPLICATION SHARD SHARDS SUBSCRIPTION SUBSCRIPTIONS CONTINUOUS QUERIES
    DIAGNOSTICS STATS GRANTS DATABASES DATABASE WRITE BEGIN RESAMPLE DESTINATIONS EXPLAIN
    ANALYZE""".split()
)

# Allowed SHOW statements (keyword sequences following SHOW).
ALLOWED_SHOW = (
    ("MEASUREMENTS",),
    ("MEASUREMENT", "CARDINALITY"),
    ("MEASUREMENT", "EXACT", "CARDINALITY"),
    ("FIELD", "KEYS"),
    ("FIELD", "KEY", "CARDINALITY"),
    ("FIELD", "KEY", "EXACT", "CARDINALITY"),
    ("TAG", "KEYS"),
    ("TAG", "KEY", "CARDINALITY"),
    ("TAG", "KEY", "EXACT", "CARDINALITY"),
    ("TAG", "VALUES"),
    ("TAG", "VALUES", "CARDINALITY"),
    ("TAG", "VALUES", "EXACT", "CARDINALITY"),
    ("SERIES",),
    ("SERIES", "CARDINALITY"),
    ("SERIES", "EXACT", "CARDINALITY"),
    ("RETENTION", "POLICIES"),
)

_OPERATORS = ("=~", "!~", "<>", "!=", "<=", ">=", "::", "=", "<", ">", "+", "-", "*", "/", "%", "&", "|", "^")
_PUNCT = "(),;."
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER_RE = re.compile(r"(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?(?:ns|ms|u|µ|s|m|h|d|w)?")
MAX_QUERY_LENGTH = 8000


@dataclass(frozen=True)
class Token:
    kind: str
    value: str  # unescaped value for strings/identifiers/regex; raw text otherwise
    pos: int

    @property
    def upper(self) -> str:
        return self.value.upper() if self.kind == WORD else ""

    def is_keyword(self, *words: str) -> bool:
        return self.kind == WORD and self.value.upper() in words


def _read_quoted(text: str, start: int, quote: str) -> tuple[str, int]:
    """Read a quoted literal starting at ``start`` (the quote char)."""
    out: list[str] = []
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            if i + 1 >= n:
                break
            nxt = text[i + 1]
            if quote == "/":
                # Regex escapes are kept verbatim except the escaped delimiter.
                out.append(nxt if nxt == "/" else "\\" + nxt)
            else:
                out.append(nxt)
            i += 2
            continue
        if ch == quote:
            return "".join(out), i + 1
        out.append(ch)
        i += 1
    raise InfluxQLValidationError(f"Unterminated quoted literal starting at position {start}")


def _division_allowed(prev: Token | None) -> bool:
    """A '/' is a division operator only directly after an operand."""
    if prev is None:
        return False
    if prev.kind in (QIDENT, STRING, NUMBER, REGEX):
        return True
    if prev.kind == PUNCT and prev.value == ")":
        return True
    if prev.kind == WORD and prev.value.upper() not in KEYWORDS:
        return True
    return False


def tokenize(text: str) -> list[Token]:
    """Tokenize InfluxQL. Comments are rejected to avoid parser differentials."""
    if len(text) > MAX_QUERY_LENGTH:
        raise InfluxQLValidationError(f"Query too long (max {MAX_QUERY_LENGTH} characters)")
    tokens: list[Token] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ord(ch) < 32 or ch == "\x7f":
            raise InfluxQLValidationError("Control characters are not allowed in queries")
        if text.startswith("--", i) or text.startswith("/*", i):
            raise InfluxQLValidationError("Comments are not allowed in queries")
        if ch == "'":
            val, i = _read_quoted(text, i, "'")
            tokens.append(Token(STRING, val, i))
            continue
        if ch == '"':
            val, i = _read_quoted(text, i, '"')
            tokens.append(Token(QIDENT, val, i))
            continue
        if ch == "/" and not _division_allowed(tokens[-1] if tokens else None):
            val, i = _read_quoted(text, i, "/")
            tokens.append(Token(REGEX, val, i))
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            m = _NUMBER_RE.match(text, i)
            if m:
                tokens.append(Token(NUMBER, m.group(0), i))
                i = m.end()
                continue
        m = _WORD_RE.match(text, i)
        if m:
            tokens.append(Token(WORD, m.group(0), i))
            i = m.end()
            continue
        for op in _OPERATORS:
            if text.startswith(op, i):
                tokens.append(Token(OP, op, i))
                i += len(op)
                break
        else:
            if ch in _PUNCT:
                tokens.append(Token(PUNCT, ch, i))
                i += 1
                continue
            raise InfluxQLValidationError(f"Unexpected character {ch!r} at position {i}")
    return tokens


@dataclass
class MeasurementPolicy:
    """Allow/deny rules for measurement names (regular expressions, full match)."""

    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._allow = [re.compile(p) for p in self.allow if p]
        self._deny = [re.compile(p) for p in self.deny if p]

    @property
    def restricted(self) -> bool:
        return bool(self._allow or self._deny)

    def is_allowed(self, measurement: str) -> bool:
        if any(p.fullmatch(measurement) for p in self._deny):
            return False
        if self._allow and not any(p.fullmatch(measurement) for p in self._allow):
            return False
        return True


@dataclass
class ValidatedQuery:
    text: str
    statement: str  # "SELECT" or "SHOW <...>"
    measurements: list[str]
    uses_regex_source: bool


def _is_ident(tok: Token) -> bool:
    return tok.kind in (QIDENT, WORD)


def _parse_source(tokens: list[Token], i: int) -> tuple[list[str | None], bool, int]:
    """Parse a (possibly qualified) measurement reference starting at index i.

    Returns (parts, is_regex, next_index). ``None`` marks a regex or an omitted
    retention policy (``db..measurement``).
    """
    parts: list[str | None] = []
    is_regex = False
    expect_part = True
    while i < len(tokens):
        tok = tokens[i]
        if expect_part:
            if tok.kind == REGEX:
                parts.append(None)
                is_regex = True
            elif _is_ident(tok):
                parts.append(tok.value)
            elif tok.kind == PUNCT and tok.value == "." and parts:
                parts.append(None)  # db..measurement
                i += 1
                continue
            else:
                raise InfluxQLValidationError(f"Unexpected token {tok.value!r} in FROM clause")
            expect_part = False
            i += 1
            continue
        if tok.kind == PUNCT and tok.value == ".":
            expect_part = True
            i += 1
            continue
        break
    if expect_part:
        raise InfluxQLValidationError("Incomplete measurement reference")
    if len(parts) > 3:
        raise InfluxQLValidationError("Invalid measurement reference")
    return parts, is_regex, i


def validate_query(text: str, database: str, policy: MeasurementPolicy | None = None) -> ValidatedQuery:
    """Validate that ``text`` is a single, read-only InfluxQL statement for ``database``."""
    if not isinstance(text, str) or not text.strip():
        raise InfluxQLValidationError("Empty query")
    tokens = tokenize(text)
    semis = [k for k, t in enumerate(tokens) if t.kind == PUNCT and t.value == ";"]
    if semis:
        if len(semis) > 1 or semis[0] != len(tokens) - 1:
            raise InfluxQLValidationError("Multiple statements are not allowed")
        tokens = tokens[:-1]
    if not tokens:
        raise InfluxQLValidationError("Empty query")

    for tok in tokens:
        if tok.kind == WORD and tok.upper in FORBIDDEN_KEYWORDS:
            raise InfluxQLValidationError(f"Keyword {tok.upper} is not allowed (read-only access)")

    first = tokens[0]
    if first.is_keyword("SELECT"):
        statement = "SELECT"
    elif first.is_keyword("SHOW"):
        words = tuple(t.upper for t in tokens[1:5])
        statement = ""
        for allowed in sorted(ALLOWED_SHOW, key=len, reverse=True):
            if words[: len(allowed)] == allowed:
                statement = "SHOW " + " ".join(allowed)
                break
        if not statement:
            raise InfluxQLValidationError(
                "Only SHOW MEASUREMENTS, FIELD KEYS, TAG KEYS, TAG VALUES, SERIES, "
                "RETENTION POLICIES and CARDINALITY statements are allowed"
            )
    else:
        raise InfluxQLValidationError("Only SELECT and SHOW statements are allowed")

    for tok in tokens[1:]:
        if tok.is_keyword("SHOW"):
            raise InfluxQLValidationError("Nested SHOW statements are not allowed")
        if statement != "SELECT" and tok.is_keyword("SELECT"):
            raise InfluxQLValidationError("SELECT inside SHOW statements is not allowed")

    measurements: list[str] = []
    uses_regex = False
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.is_keyword("ON"):
            if i + 1 >= n or not _is_ident(tokens[i + 1]):
                raise InfluxQLValidationError("ON must be followed by a database name")
            if tokens[i + 1].value != database:
                raise InfluxQLValidationError(f"Access to database {tokens[i + 1].value!r} is not allowed")
            i += 2
            continue
        if tok.is_keyword("FROM"):
            i += 1
            while i < n:
                nxt = tokens[i]
                if nxt.kind == PUNCT and nxt.value == "(":
                    break  # subquery; its FROM is handled by the outer loop
                parts, is_regex, i = _parse_source(tokens, i)
                if len(parts) == 3 and parts[0] != database:
                    raise InfluxQLValidationError(f"Access to database {parts[0]!r} is not allowed")
                if is_regex:
                    uses_regex = True
                else:
                    measurements.append(parts[-1])  # type: ignore[arg-type]
                if i < n and tokens[i].kind == PUNCT and tokens[i].value == ",":
                    i += 1
                    continue
                break
            continue
        if tok.is_keyword("WITH") and i + 1 < n and tokens[i + 1].is_keyword("MEASUREMENT"):
            j = i + 2
            if j + 1 < n and tokens[j].kind == OP:
                target = tokens[j + 1]
                if tokens[j].value == "=" and _is_ident(target):
                    measurements.append(target.value)
                else:
                    uses_regex = True
            i = j + 2
            continue
        i += 1

    if policy is not None and policy.restricted:
        if uses_regex and statement == "SELECT":
            raise InfluxQLValidationError(
                "Regular expressions in FROM are not allowed while measurement restrictions are active"
            )
        for m in measurements:
            if not policy.is_allowed(m):
                raise InfluxQLValidationError(f"Access to measurement {m!r} is not allowed")

    return ValidatedQuery(
        text=text.strip().rstrip(";").strip(),
        statement=statement,
        measurements=measurements,
        uses_regex_source=uses_regex,
    )


def quote_ident(name: str) -> str:
    """Quote an identifier (measurement, field, tag key) for InfluxQL."""
    if not isinstance(name, str) or not name:
        raise InfluxQLValidationError("Identifier must be a non-empty string")
    if any(ord(c) < 32 for c in name):
        raise InfluxQLValidationError("Identifier contains control characters")
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def quote_string(value: object) -> str:
    """Quote a string literal (e.g. a tag value) for InfluxQL."""
    value = str(value)
    if any(ord(c) < 32 for c in value):
        raise InfluxQLValidationError("String contains control characters")
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def quote_regex(pattern: str) -> str:
    """Quote a regular expression literal for InfluxQL."""
    try:
        re.compile(pattern)
    except re.error as exc:
        raise InfluxQLValidationError(f"Invalid regular expression: {exc}") from exc
    if any(ord(c) < 32 for c in pattern):
        raise InfluxQLValidationError("Regex contains control characters")
    return "/" + pattern.replace("\\/", "/").replace("/", "\\/") + "/"
