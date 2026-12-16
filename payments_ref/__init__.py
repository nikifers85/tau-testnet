"""Reference model for the bounty 01 design (IDNI/tau-testnet#34, #35, #63).

Not node code.  It states the design precisely enough to run it: the stream map
(`band`), the screen of a payment rule text and its split into parts (`form`),
the evaluation of the parts on main's own policy worker and the real engine
(`evaluator`), and the one path step -> decode -> check -> apply -> record on a
small ledger (`machine`).  Nothing under this package changes a file of main.
"""
