"""The rule texts of the design.  No number and no key is written in any of
them: every term is a register of the order or of the holding, so one text
serves every payment of its kind."""
from __future__ import annotations

from payments_ref.band import ARRIVAL, CLOCK, REQUEST, I, O, c
from payments_ref.band import KEY, TEXT

ZERO_KEY, ZERO_TEXT = c(0, KEY), c(0, TEXT)


def _list(*cases_then_last):
    """(guard, leaf), ..., last leaf -> the decision list."""
    *cases, last = cases_then_last
    text = "(%s)" % last
    for guard, leaf in reversed(cases):
        text = "((%s) ? (%s) : %s)" % (guard, leaf, text)
    return text[1:-1] if cases else last


def _all(*parts):
    return " && ".join(parts)


# --- SPLIT: an arrival order -------------------------------------------------
# Order registers: s0/s1 the share (numerator, denominator), s2..s5 the terms the
# holding starts with (start, deadline, window length, cap per window), s6 the
# least arrival that is split; k0 the beneficiary, h0 the text the share is held
# under.  The denominator is bounded so that the product cannot wrap bv[64].
SPLIT = _list(
    (_all(f"{I('trigger')} = {c(ARRIVAL)}", f"!({I('s1')} = {c(0)})", f"{I('s0')} <= {I('s1')}",
          f"{I('s1')} <= {c(1 << 32)}", f"{I('amount')} >= {I('s6')}"),
     _all(f"{O('amount0')} = ({I('amount')} * {I('s0')}) / {I('s1')}",
          f"{O('to0')} = {I('k0')}", f"{O('under0')} = {I('h0')}",
          f"{O('new_s0')} = {I('s2')}", f"{O('new_s1')} = {I('s3')}",
          f"{O('new_s2')} = {I('s4')}", f"{O('new_s3')} = {I('s5')}",
          f"{O('new_wake')} = {I('s3')}")),
    _all(f"{O('amount0')} = {c(0)}", f"{O('to0')} = {ZERO_KEY}", f"{O('under0')} = {ZERO_TEXT}",
         f"{O('new_s0')} = {c(0)}", f"{O('new_s1')} = {c(0)}", f"{O('new_s2')} = {c(0)}",
         f"{O('new_s3')} = {c(0)}", f"{O('new_wake')} = {c(0)}"),
)

# --- ALLOWANCE: a holding's text ---------------------------------------------
# Holding registers: s0 start, s1 deadline, s2 window length, s3 cap per window
# (terms: the text never writes them), s4 start of the open window, s5 drawn in it.
_DRAW = _all(f"{I('trigger')} = {c(REQUEST)}", f"{I('actor')} = {I('beneficiary')}",
             f"{I('now')} >= {I('s0')}", f"{I('now')} < {I('s1')}",
             f"!({I('amount')} = {c(0)})", f"{I('amount')} <= {I('available')}")
ALLOWANCE = _list(
    # a draw that opens a window
    (_all(_DRAW, f"{I('amount')} <= {I('s3')}", f"{I('now')} >= {I('s4')} + {I('s2')}"),
     _all(f"{O('amount0')} = {I('amount')}", f"{O('to0')} = {I('beneficiary')}",
          f"{O('s4')} = {I('now')}", f"{O('s5')} = {I('amount')}")),
    # a draw inside the open window, while it leaves room under the cap
    (_all(_DRAW, f"{I('s5')} <= {I('s3')}", f"{I('amount')} <= {I('s3')} - {I('s5')}"),
     _all(f"{O('amount0')} = {I('amount')}", f"{O('to0')} = {I('beneficiary')}",
          f"{O('s4')} = {I('s4')}", f"{O('s5')} = {I('s5')} + {I('amount')}")),
    # the deadline, on the clock or on anyone's request: the rest goes back
    (f"{I('now')} >= {I('s1')}",
     _all(f"{O('amount0')} = {I('available')}", f"{O('to0')} = {I('source')}",
          f"{O('s4')} = {I('s4')}", f"{O('s5')} = {I('s5')}")),
    # anything else: nothing
    _all(f"{O('amount0')} = {c(0)}", f"{O('to0')} = {ZERO_KEY}",
         f"{O('s4')} = {I('s4')}", f"{O('s5')} = {I('s5')}"),
)

# --- ROUTE: an arrival order (#35) -------------------------------------------
# s0 the share in basis points, s1 the least arrival that is routed, s2 from
# when, s3 until when; k0 the destination.  The same text is a royalty: s0 = 500
# and k0 the creator.  The share is the exact floor for every amount: the
# product is taken at bv[64], where an amount of main (bv[24]) cannot wrap it.
ROUTE = _list(
    (_all(f"{I('trigger')} = {c(ARRIVAL)}", f"{I('s0')} <= {c(9000)}", f"{I('amount')} >= {I('s1')}",
          f"{I('now')} >= {I('s2')}", f"{I('now')} < {I('s3')}"),
     _all(f"{O('amount0')} = ({I('amount')} * {I('s0')}) / {c(10000)}", f"{O('to0')} = {I('k0')}")),
    _all(f"{O('amount0')} = {c(0)}", f"{O('to0')} = {ZERO_KEY}"),
)

# --- TIMELOCK: a holding's text ----------------------------------------------
# s0 from when the beneficiary may take it, s1 the deadline after which the rest
# goes back to the source.
TIMELOCK = _list(
    (_all(f"{I('trigger')} = {c(REQUEST)}", f"{I('actor')} = {I('beneficiary')}",
          f"{I('now')} >= {I('s0')}", f"{I('now')} < {I('s1')}"),
     _all(f"{O('amount0')} = {I('available')}", f"{O('to0')} = {I('beneficiary')}")),
    (f"{I('now')} >= {I('s1')}",
     _all(f"{O('amount0')} = {I('available')}", f"{O('to0')} = {I('source')}")),
    _all(f"{O('amount0')} = {c(0)}", f"{O('to0')} = {ZERO_KEY}"),
)

# --- RENT: an order on the payer's own balance (#34) ---------------------------
# s0 the amount, s1 the day of the month, s2 the window in days, s3 the month
# last paid, s4 the end (a block time); k0 the payee.  Day s1, or the last day
# of a month that has no day s1.  Paid at most once in a calendar month; inside
# the window the clock tries again a day later while the money is short; after
# it the month is skipped, never caught up.  Anyone may ask; the clock needs nobody.
_DAY = 86400
_OPEN = _all(f"!({I('s3')} = {I('month')})", f"{I('now')} < {I('s4')}", f"!({I('s0')} = {c(0)})")
_PAYABLE = _all(_OPEN, f"{I('available')} >= {I('s0')}")
_IN_WINDOW = _all(f"{I('day')} >= {I('s1')}", f"{I('day')} < {I('s1')} + {I('s2')}")
_LAST_DAY = _all(f"{I('days_in_month')} < {I('s1')}", f"{I('day')} = {I('days_in_month')}")
_NEXT_HAS_DAY = f"{I('s1')} <= {I('days_in_next_month')}"
_WAKE_ON_DAY = f"{O('wake')} = {I('next_month_start')} + (({I('s1')} - {c(1)}) * {c(_DAY)})"
_WAKE_ON_LAST = f"{O('wake')} = {I('next_month_start')} + (({I('days_in_next_month')} - {c(1)}) * {c(_DAY)})"
_PAY = _all(f"{O('amount0')} = {I('s0')}", f"{O('to0')} = {I('k0')}", f"{O('s3')} = {I('month')}")
_NO_PAY = _all(f"{O('amount0')} = {c(0)}", f"{O('to0')} = {ZERO_KEY}", f"{O('s3')} = {I('s3')}")
_ON_CLOCK = _all(f"{I('trigger')} = {c(CLOCK)}", f"!({I('s3')} = {I('month')})", f"{I('now')} < {I('s4')}")
RENT = _list(
    (_all(_PAYABLE, _IN_WINDOW, _NEXT_HAS_DAY), _all(_PAY, _WAKE_ON_DAY)),
    (_all(_PAYABLE, _IN_WINDOW), _all(_PAY, _WAKE_ON_LAST)),
    (_all(_PAYABLE, _LAST_DAY, _NEXT_HAS_DAY), _all(_PAY, _WAKE_ON_DAY)),
    (_all(_PAYABLE, _LAST_DAY), _all(_PAY, _WAKE_ON_LAST)),
    # the money is short and tomorrow is still inside the window: look again in a day
    (_all(_ON_CLOCK, _IN_WINDOW, f"{I('day')} + {c(1)} < {I('s1')} + {I('s2')}",
          f"{I('day')} < {I('days_in_month')}"),
     _all(_NO_PAY, f"{O('wake')} = {I('now')} + {c(_DAY)}")),
    # the window is over, or it was the last day: this month is skipped
    (_all(_ON_CLOCK, _NEXT_HAS_DAY), _all(_NO_PAY, _WAKE_ON_DAY)),
    (_ON_CLOCK, _all(_NO_PAY, _WAKE_ON_LAST)),
    _all(_NO_PAY, f"{O('wake')} = {I('wake_now')}"),
)

# --- ESCROW: a holding's text (#63) --------------------------------------------
# The poster funds it (source), the worker is its beneficiary.  k0, k1 two
# reviewers; s0 the fee of each, s1 the holdback, s2 when the holdback opens,
# s3 the deadline of the holdback, s4 the deadline of the escrow, s5 who has
# approved (0 nobody, 1 k0, 2 k1); h0 the text the holdback is held under.
# Two approvals settle it in one step: both fees, the holdback into a second
# holding, the rest to the worker; the four amounts sum to what is held.
_ASK = _all(f"{I('trigger')} = {c(REQUEST)}", f"{I('now')} < {I('s4')}")
_COVERED = _all(f"{I('s1')} <= {I('available')}", f"{I('s0')} + {I('s0')} <= {I('available')} - {I('s1')}")
_SETTLE = _all(
    f"{O('amount0')} = {I('s0')}", f"{O('to0')} = {I('k0')}", f"{O('under0')} = {ZERO_TEXT}",
    f"{O('amount1')} = {I('s0')}", f"{O('to1')} = {I('k1')}", f"{O('under1')} = {ZERO_TEXT}",
    f"{O('amount2')} = {I('s1')}", f"{O('to2')} = {I('beneficiary')}", f"{O('under2')} = {I('h0')}",
    f"{O('amount3')} = (({I('available')} - {I('s0')}) - {I('s0')}) - {I('s1')}",
    f"{O('to3')} = {I('beneficiary')}", f"{O('under3')} = {ZERO_TEXT}",
    f"{O('s5')} = {c(3)}", f"{O('new_s0')} = {I('s2')}", f"{O('new_s1')} = {I('s3')}",
    f"{O('new_wake')} = {I('s3')}")


def _escrow_leaf(amount0, to0, approved):
    return _all(
        f"{O('amount0')} = {amount0}", f"{O('to0')} = {to0}", f"{O('under0')} = {ZERO_TEXT}",
        f"{O('amount1')} = {c(0)}", f"{O('to1')} = {ZERO_KEY}", f"{O('under1')} = {ZERO_TEXT}",
        f"{O('amount2')} = {c(0)}", f"{O('to2')} = {ZERO_KEY}", f"{O('under2')} = {ZERO_TEXT}",
        f"{O('amount3')} = {c(0)}", f"{O('to3')} = {ZERO_KEY}", f"{O('under3')} = {ZERO_TEXT}",
        f"{O('s5')} = {approved}", f"{O('new_s0')} = {c(0)}", f"{O('new_s1')} = {c(0)}",
        f"{O('new_wake')} = {c(0)}")


ESCROW = _list(
    (_all(_ASK, f"{I('actor')} = {I('k1')}", f"{I('s5')} = {c(1)}", _COVERED), _SETTLE),
    (_all(_ASK, f"{I('actor')} = {I('k0')}", f"{I('s5')} = {c(2)}", _COVERED), _SETTLE),
    (_all(_ASK, f"{I('actor')} = {I('k0')}", f"{I('s5')} = {c(0)}"), _escrow_leaf(c(0), ZERO_KEY, c(1))),
    (_all(_ASK, f"{I('actor')} = {I('k1')}", f"{I('s5')} = {c(0)}"), _escrow_leaf(c(0), ZERO_KEY, c(2))),
    (f"{I('now')} >= {I('s4')}", _escrow_leaf(I('available'), I('source'), I('s5'))),
    _escrow_leaf(c(0), ZERO_KEY, I('s5')),
)

ALL = {"SPLIT": SPLIT, "ALLOWANCE": ALLOWANCE, "ROUTE": ROUTE, "TIMELOCK": TIMELOCK,
       "RENT": RENT, "ESCROW": ESCROW}

# --- OPEN: an order that makes a holding out of its owner's balance -----------
# On the owner's request it holds the requested amount for the key the request
# names, under the text in h0, and hands the holding the order's own registers:
# s0..s5, k0, k1, and h1 as the holding's h0.  Its wake is the order's s6.
OPEN = _list(
    (_all(f"{I('trigger')} = {c(REQUEST)}", f"{I('actor')} = {I('owner')}",
          f"!({I('amount')} = {c(0)})", f"{I('amount')} <= {I('available')}"),
     _all(f"{O('amount0')} = {I('amount')}", f"{O('to0')} = {I('named')}", f"{O('under0')} = {I('h0')}",
          *[f"{O('new_s%d' % n)} = {I('s%d' % n)}" for n in range(6)],
          f"{O('new_k0')} = {I('k0')}", f"{O('new_k1')} = {I('k1')}", f"{O('new_h0')} = {I('h1')}",
          f"{O('new_wake')} = {I('s6')}")),
    _all(f"{O('amount0')} = {c(0)}", f"{O('to0')} = {ZERO_KEY}", f"{O('under0')} = {ZERO_TEXT}",
         *[f"{O('new_s%d' % n)} = {c(0)}" for n in range(6)],
         f"{O('new_k0')} = {ZERO_KEY}", f"{O('new_k1')} = {ZERO_KEY}", f"{O('new_h0')} = {ZERO_TEXT}",
         f"{O('new_wake')} = {c(0)}"),
)
ALL["OPEN"] = OPEN
