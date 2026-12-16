"""The stream map of a payment rule: one band, one meaning and one width per number.

Inputs  i400-i432 are the facts of a step; outputs o400-o452 are what the rule
writes.  Scalars (amounts, times, codes, registers) are bv[64]; keys are
bv[384], as main types a public key; the hash of a rule text is bv[256].
"""
from __future__ import annotations

SCALAR, KEY, TEXT = 64, 384, 256

# Triggers (i400).
ARRIVAL, REQUEST, CLOCK = 1, 2, 3

INPUTS = {
    400: ("trigger", SCALAR),          # 1 arrival, 2 request, 3 clock
    401: ("available", SCALAR),        # what this step may spend
    402: ("amount", SCALAR),           # what arrived / what the request names / 0
    403: ("actor", KEY),               # who paid / who asks / 0
    404: ("named", KEY),               # the key a request names / 0
    405: ("owner", KEY),
    406: ("source", KEY),              # who funded a holding / 0 for an order
    407: ("beneficiary", KEY),         # of a holding / 0 for an order
    408: ("now", SCALAR),              # block time, seconds
    409: ("created", SCALAR),          # block time at which the instance was made
    410: ("month", SCALAR),            # months since January 1970, UTC
    411: ("day", SCALAR),              # day of the month, 1-31
    412: ("days_in_month", SCALAR),
    413: ("next_month_start", SCALAR), # block time at which the next month starts
    414: ("days_in_next_month", SCALAR),
    420: ("s0", SCALAR), 421: ("s1", SCALAR), 422: ("s2", SCALAR), 423: ("s3", SCALAR),
    424: ("s4", SCALAR), 425: ("s5", SCALAR), 426: ("s6", SCALAR), 427: ("s7", SCALAR),
    428: ("k0", KEY), 429: ("k1", KEY),
    430: ("h0", TEXT), 431: ("h1", TEXT),
    432: ("wake_now", SCALAR),         # the wake the instance has stored; 0 = none
}

OUTPUTS = {
    400: ("amount0", SCALAR), 401: ("amount1", SCALAR), 402: ("amount2", SCALAR), 403: ("amount3", SCALAR),
    404: ("to0", KEY), 405: ("to1", KEY), 406: ("to2", KEY), 407: ("to3", KEY),
    408: ("under0", TEXT), 409: ("under1", TEXT), 410: ("under2", TEXT), 411: ("under3", TEXT),
    420: ("s0", SCALAR), 421: ("s1", SCALAR), 422: ("s2", SCALAR), 423: ("s3", SCALAR),
    424: ("s4", SCALAR), 425: ("s5", SCALAR), 426: ("s6", SCALAR), 427: ("s7", SCALAR),
    428: ("k0", KEY), 429: ("k1", KEY),
    430: ("h0", TEXT), 431: ("h1", TEXT),
    432: ("wake", SCALAR),             # next clock step; 0 = none
    440: ("new_s0", SCALAR), 441: ("new_s1", SCALAR), 442: ("new_s2", SCALAR), 443: ("new_s3", SCALAR),
    444: ("new_s4", SCALAR), 445: ("new_s5", SCALAR), 446: ("new_s6", SCALAR), 447: ("new_s7", SCALAR),
    448: ("new_k0", KEY), 449: ("new_k1", KEY),
    450: ("new_h0", TEXT), 451: ("new_h1", TEXT),
    452: ("new_wake", SCALAR),
}

# Written only by the node's own parts, never named in a registered text:
# a guard's answer, and the trigger echoed so that every part reads an input.
HIT, ECHO = 498, 499

ACTIONS = 4
REGISTERS = 12                         # s0..s7, k0, k1, h0, h1
REGISTER_WIDTHS = (SCALAR,) * 8 + (KEY,) * 2 + (TEXT,) * 2
WAKE_IN, WAKE_OUT, NEW_WAKE_OUT = 432, 432, 452

# main's ledger types an amount bv[24] (tau_defs.TRANSFER_VALUE_BV_WIDTH).
MAX_AMOUNT = (1 << 24) - 1


def i(n: int) -> str:
    return f"i{n}[t]:bv[{INPUTS[n][1]}]"


def o(n: int) -> str:
    width = SCALAR if n in (HIT, ECHO) else OUTPUTS[n][1]
    return f"o{n}[t]:bv[{width}]"


def c(value: int, width: int = SCALAR) -> str:
    return "{ %d }:bv[%d]" % (value, width)


_BY_NAME_IN = {name: n for n, (name, _) in INPUTS.items()}
_BY_NAME_OUT = {name: n for n, (name, _) in OUTPUTS.items()}


def I(name: str) -> str:
    """Input by name, e.g. I("now")."""
    return i(_BY_NAME_IN[name])


def O(name: str) -> str:
    """Output by name, e.g. O("amount0")."""
    return o(_BY_NAME_OUT[name])
