"""The screen of a payment rule text, and its split into parts.

A payment rule text is a decision list in main's rule syntax:

    (G1) ? (L1) : ( (G2) ? (L2) : ( ... : (Ln) ) )

  * a guard G reads inputs only: `||` of `&&` of comparisons, a comparison
    between two terms of at most one `+` or `-`;
  * a leaf L is `&&` of `output = expression`, the expression reading inputs
    only, over `+ - * /`;
  * every leaf writes the same outputs, each once;
  * every stream is one of the band, at its width; nothing else is admitted
    (no bitwise operator, no shift, no quantifier, no step other than [t]).

The first guard that holds selects its leaf; the last leaf is taken when none
holds.  So a text has exactly one result for every input, by its form.

The screen is this parser.  It asks the engine nothing, so its verdict is the
same on every node, and it yields the parts the node builds and steps instead
of the whole text: one part per guard, one per leaf.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from payments_ref import band

MAX_TEXT_BYTES = 8192
MAX_CASES = 8                # guards in one text
MAX_GUARD_COMPARISONS = 8    # comparisons in one guard
MAX_ASSIGN_OPS = 4           # + - * / in one assignment
MAX_LEAF_MULDIV = 8          # * and / in one leaf
MAX_LEAF_ASSIGNMENTS = 16    # outputs one leaf writes

_TOKEN = re.compile(
    r"""
    (?P<ws>[ \t\r\n]+)
  | (?P<stream>(?P<io>[io])(?P<num>0|[1-9][0-9]*)\[t\]:bv\[(?P<sw>[1-9][0-9]*)\])
  | (?P<const>\{[ ]*(?:\#x(?P<hex>[0-9A-Fa-f]+)|(?P<dec>0|[1-9][0-9]*))[ ]*\}:bv\[(?P<cw>[1-9][0-9]*)\])
  | (?P<op>&&|\|\||!=|<=|>=|[=<>+\-*/!()?:])
    """,
    re.X,
)

_CMP = ("=", "!=", "<", "<=", ">", ">=")


class NotAPaymentRule(ValueError):
    """The text is outside the admitted form; the message says where."""


@dataclass(frozen=True)
class Tok:
    kind: str            # "in", "out", "const", "op"
    text: str            # canonical spelling
    width: int = 0
    num: int = 0


@dataclass
class Rule:
    text: str                                # canonical text
    guards: List[str]                        # canonical guard texts, in order
    leaves: List[str]                        # canonical leaf texts; one more than guards
    outputs: Dict[int, int]                  # output number -> width, the same in every leaf
    inputs: Dict[int, int]
    comparisons: int = 0
    muldiv: int = 0
    text_hash: str = ""
    guard_parts: List[str] = field(default_factory=list)
    leaf_parts: List[str] = field(default_factory=list)

    @property
    def parts(self) -> List[str]:
        return self.guard_parts + self.leaf_parts


def _fail(message: str) -> NotAPaymentRule:
    return NotAPaymentRule(message)


def tokenize(text: str) -> List[Tok]:
    if not isinstance(text, str):
        raise _fail("a rule text is a string")
    tokens: List[Tok] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if m is None:
            raise _fail("not admitted at byte %d: %r" % (pos, text[pos:pos + 24]))
        pos = m.end()
        if m.group("ws"):
            continue
        if m.group("stream"):
            io, num, width = m.group("io"), int(m.group("num")), int(m.group("sw"))
            table = band.INPUTS if io == "i" else band.OUTPUTS
            if num not in table:
                raise _fail("%s%d is not a stream of the payment band" % (io, num))
            if table[num][1] != width:
                raise _fail("%s%d is bv[%d] in the band, not bv[%d]" % (io, num, table[num][1], width))
            tokens.append(Tok("in" if io == "i" else "out", "%s%d[t]:bv[%d]" % (io, num, width), width, num))
        elif m.group("const"):
            width = int(m.group("cw"))
            value = int(m.group("hex"), 16) if m.group("hex") is not None else int(m.group("dec"))
            if width not in (band.SCALAR, band.KEY, band.TEXT):
                raise _fail("a constant is bv[64], bv[384] or bv[256]")
            if value >= 1 << width:
                raise _fail("a constant does not fit its width")
            tokens.append(Tok("const", "{ %d }:bv[%d]" % (value, width), width, value))
        else:
            tokens.append(Tok("op", m.group("op")))
    return tokens


class _Parser:
    def __init__(self, tokens: List[Tok]):
        self.t = tokens
        self.match = self._pair(tokens)
        self.inputs: Dict[int, int] = {}
        self.comparisons = 0
        self.muldiv = 0

    @staticmethod
    def _pair(tokens: List[Tok]) -> Dict[int, int]:
        stack, match = [], {}
        for idx, tok in enumerate(tokens):
            if tok.kind == "op" and tok.text == "(":
                stack.append(idx)
            elif tok.kind == "op" and tok.text == ")":
                if not stack:
                    raise _fail("a ')' has no '('")
                match[stack.pop()] = idx
        if stack:
            raise _fail("a '(' is not closed")
        return match

    def is_op(self, idx: int, op: str) -> bool:
        return idx < len(self.t) and self.t[idx].kind == "op" and self.t[idx].text == op

    def strip(self, lo: int, hi: int) -> Tuple[int, int]:
        """Drop parentheses that wrap the whole range [lo, hi)."""
        while hi - lo >= 2 and self.is_op(lo, "(") and self.match.get(lo) == hi - 1:
            lo, hi = lo + 1, hi - 1
        return lo, hi

    def split(self, lo: int, hi: int, op: str) -> List[Tuple[int, int]]:
        """Split [lo, hi) at top-level occurrences of `op`."""
        parts, start, idx = [], lo, lo
        while idx < hi:
            if self.is_op(idx, "("):
                idx = self.match[idx] + 1
                continue
            if self.is_op(idx, op):
                parts.append((start, idx))
                start = idx + 1
            idx += 1
        parts.append((start, hi))
        return parts

    # --- the decision list ---------------------------------------------------

    def text(self, lo: int, hi: int, guards: list, leaves: list) -> None:
        lo, hi = self.strip(lo, hi)
        if self.is_op(lo, "(") and self.is_op(self.match[lo] + 1, "?"):
            g_end = self.match[lo]
            if not self.is_op(g_end + 2, "("):
                raise _fail("after '?' a leaf in parentheses is expected")
            l_end = self.match[g_end + 2]
            if not self.is_op(l_end + 1, ":") or not self.is_op(l_end + 2, "(") \
                    or self.match[l_end + 2] != hi - 1:
                raise _fail("after a leaf, ': ( the rest )' is expected")
            guards.append(self.guard(lo + 1, g_end))
            leaves.append(self.leaf(g_end + 3, l_end))
            if len(guards) > MAX_CASES:
                raise _fail("more than %d cases" % MAX_CASES)
            self.text(l_end + 3, hi - 1, guards, leaves)
            return
        if any(self.is_op(idx, "?") or self.is_op(idx, ":") for idx in range(lo, hi)):
            raise _fail("a case is written (guard) ? (leaf) : (rest)")
        leaves.append(self.leaf(lo, hi))

    # --- guards --------------------------------------------------------------

    def guard(self, lo: int, hi: int) -> str:
        lo, hi = self.strip(lo, hi)
        count_before = self.comparisons
        alternatives = []
        for a_lo, a_hi in self.split(lo, hi, "||"):
            a_lo, a_hi = self.strip(a_lo, a_hi)
            literals = [self.literal(*rng) for rng in self.split(a_lo, a_hi, "&&")]
            alternatives.append(" && ".join(literals))
        if self.comparisons - count_before > MAX_GUARD_COMPARISONS:
            raise _fail("more than %d comparisons in one guard" % MAX_GUARD_COMPARISONS)
        if len(alternatives) == 1:
            return alternatives[0]
        return " || ".join("(%s)" % a for a in alternatives)

    def literal(self, lo: int, hi: int) -> str:
        lo, hi = self.strip(lo, hi)
        if lo >= hi:
            raise _fail("an empty condition")
        if self.is_op(lo, "!"):
            return "!(%s)" % self.comparison(*self.strip(lo + 1, hi))
        return "(%s)" % self.comparison(lo, hi)

    def comparison(self, lo: int, hi: int) -> str:
        where = [idx for idx in range(lo, hi)
                 if self.t[idx].kind == "op" and self.t[idx].text in _CMP]
        if len(where) != 1:
            raise _fail("a condition is one comparison between two terms")
        op = where[0]
        left, lw = self.guard_term(lo, op)
        right, rw = self.guard_term(op + 1, hi)
        if lw != rw:
            raise _fail("a comparison between bv[%d] and bv[%d]" % (lw, rw))
        if lw != band.SCALAR and self.t[op].text not in ("=", "!="):
            raise _fail("keys and text hashes are compared with = or != only")
        self.comparisons += 1
        return "%s %s %s" % (left, self.t[op].text, right)

    def guard_term(self, lo: int, hi: int) -> Tuple[str, int]:
        lo, hi = self.strip(lo, hi)
        if hi - lo == 1:
            return self.atom(lo)
        if hi - lo == 3 and self.t[lo + 1].kind == "op" and self.t[lo + 1].text in ("+", "-"):
            left, lw = self.atom(lo)
            right, rw = self.atom(lo + 2)
            if lw != band.SCALAR or rw != band.SCALAR:
                raise _fail("arithmetic is on bv[64] only")
            return "%s %s %s" % (left, self.t[lo + 1].text, right), band.SCALAR
        raise _fail("a guard term is an input, a constant, or two of them joined by + or -")

    def atom(self, idx: int) -> Tuple[str, int]:
        tok = self.t[idx]
        if tok.kind == "in":
            self.inputs[tok.num] = tok.width
            return tok.text, tok.width
        if tok.kind == "const":
            return tok.text, tok.width
        if tok.kind == "out":
            raise _fail("an output is read: o%d" % tok.num)
        raise _fail("an input or a constant is expected, not %r" % tok.text)

    # --- leaves --------------------------------------------------------------

    def leaf(self, lo: int, hi: int):
        lo, hi = self.strip(lo, hi)
        written: Dict[int, int] = {}
        texts = []
        muldiv_before = self.muldiv
        for a_lo, a_hi in self.split(lo, hi, "&&"):
            a_lo, a_hi = self.strip(a_lo, a_hi)
            if a_hi - a_lo < 3 or self.t[a_lo].kind != "out" or not self.is_op(a_lo + 1, "="):
                raise _fail("a leaf is `output = expression` joined by &&")
            out = self.t[a_lo]
            if out.num in written:
                raise _fail("o%d is written twice in one leaf" % out.num)
            ops = [0]
            expr, width = self.expr(a_lo + 2, a_hi, ops)
            if width != out.width:
                raise _fail("o%d is bv[%d]; its expression is bv[%d]" % (out.num, out.width, width))
            if ops[0] > MAX_ASSIGN_OPS:
                raise _fail("more than %d operators in one assignment" % MAX_ASSIGN_OPS)
            written[out.num] = out.width
            texts.append("%s = %s" % (out.text, expr))
        if len(texts) > MAX_LEAF_ASSIGNMENTS:
            raise _fail("more than %d outputs in one leaf" % MAX_LEAF_ASSIGNMENTS)
        if self.muldiv - muldiv_before > MAX_LEAF_MULDIV:
            raise _fail("more than %d * or / in one leaf" % MAX_LEAF_MULDIV)
        return " && ".join(texts), written

    def expr(self, lo: int, hi: int, ops: list) -> Tuple[str, int]:
        """+ and - at the lower level, * and / at the higher, left to right."""
        if lo >= hi:
            raise _fail("an empty expression")
        for level in (("+", "-"), ("*", "/")):
            idx, last = lo, None
            while idx < hi:
                if self.is_op(idx, "("):
                    idx = self.match[idx] + 1
                    continue
                if self.t[idx].kind == "op" and self.t[idx].text in level and idx > lo:
                    last = idx
                idx += 1
            if last is not None:
                op = self.t[last].text
                left, lw = self.expr(lo, last, ops)
                right, rw = self.expr(last + 1, hi, ops)
                if lw != band.SCALAR or rw != band.SCALAR:
                    raise _fail("arithmetic is on bv[64] only")
                ops[0] += 1
                if op in ("*", "/"):
                    self.muldiv += 1
                return "(%s %s %s)" % (left, op, right), band.SCALAR
        if self.is_op(lo, "(") and self.match.get(lo) == hi - 1:
            return self.expr(lo + 1, hi - 1, ops)
        if hi - lo == 1:
            return self.atom(lo)
        raise _fail("an expression over inputs, constants and + - * / is expected")


def _unparen(expr: str) -> str:
    """Drop the outermost parentheses the expression printer adds."""
    if expr.startswith("(") and expr.endswith(")"):
        depth = 0
        for idx, ch in enumerate(expr):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and idx < len(expr) - 1:
                return expr
        return expr[1:-1]
    return expr


def _echo() -> str:
    # The engine does not step a spec that reads no input, and it may reduce a
    # guard that always or never holds to a constant.  Every part therefore
    # also copies the trigger to a reserved output.
    return "%s = %s" % (band.o(band.ECHO), band.i(400))


def guard_part(guard: str) -> str:
    """The part the node builds for one guard: it writes 1 or 0 on the reserved output."""
    hit = band.o(band.HIT)
    return "((%s) ? (%s = %s) : (%s = %s)) && %s" % (guard, hit, band.c(1), hit, band.c(0), _echo())


def leaf_part(leaf: str) -> str:
    """The part the node builds for one leaf."""
    return "%s && %s" % (leaf, _echo())


def screen(text: str) -> Rule:
    """Parse and screen a payment rule text; raise NotAPaymentRule if refused."""
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise _fail("more than %d bytes" % MAX_TEXT_BYTES)
    tokens = tokenize(text)
    if not tokens:
        raise _fail("an empty text")
    parser = _Parser(tokens)
    guards: List[str] = []
    leaves: List = []
    parser.text(0, len(tokens), guards, leaves)
    outputs = leaves[0][1]
    for leaf_text, written in leaves[1:]:
        if written != outputs:
            raise _fail("the leaves do not write the same outputs")
    if not outputs:
        raise _fail("a leaf writes nothing")
    leaf_texts = [_fix(leaf_text) for leaf_text, _ in leaves]
    canonical = leaf_texts[-1]
    for guard, leaf in zip(reversed(guards), reversed(leaf_texts[:-1])):
        canonical = "(%s) ? (%s) : (%s)" % (guard, leaf, canonical)
    rule = Rule(
        text=canonical, guards=guards, leaves=leaf_texts, outputs=dict(sorted(outputs.items())),
        inputs=dict(sorted(parser.inputs.items())), comparisons=parser.comparisons,
        muldiv=parser.muldiv, text_hash=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )
    rule.guard_parts = [guard_part(g) for g in guards]
    rule.leaf_parts = [leaf_part(l) for l in leaf_texts]
    return rule


def _fix(leaf_text: str) -> str:
    """Canonical leaf: outermost parentheses of each expression dropped."""
    out = []
    for assign in leaf_text.split(" && "):
        left, _, right = assign.partition(" = ")
        out.append("%s = %s" % (left, _unparen(right)))
    return " && ".join(out)


def text_id(text: str) -> int:
    """The number a rule reads or writes for a text: the sha256 of its canonical form."""
    return int(screen(text).text_hash, 16)
