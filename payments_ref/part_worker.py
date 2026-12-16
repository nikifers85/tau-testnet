"""main's policy clause worker, with one request kind added.

main's worker (tau_policy_worker.py) builds `always ( <body> ).`, keeps the
built interpreters by the hash of the body, and answers a step with the value
of o5.  A payment rule is stepped as its parts, so this worker also answers one
request for a whole rule step: it steps the guard parts in order until one
writes 1, then that case's leaf part, and returns every output of the leaf.
The cache, the build, the framing and the process handling are main's.
"""
from __future__ import annotations

import os
import sys

# Started as a script from payments_ref/, so main's modules are one directory up.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tau_policy_worker  # noqa: E402
from tau_policy_worker import (DEFAULT_CAPACITY, DEFAULT_PIN_SECONDS, RESULT_FD, _ERROR_LIMIT,  # noqa: E402
                               _Capture, _diag, _PolicyWorker, _read_frame, _write_frame)

HIT = "o498"


class _PartWorker(_PolicyWorker):
    def outputs(self, key: str, text: str, inputs: dict) -> dict:
        """One part: every output it wrote."""
        self.state_revision += 1
        itp, info = self._build(key, text)
        if itp is None:
            return {"ok": False, "phase": "build", "error": info.get("error", ""),
                    "build_seconds": info["build_seconds"]}
        reports = []
        with _Capture() as cap:
            outs, asked = self._step_interpreter(itp, inputs, reports)
        self.steps += 1
        if outs is None:
            return {"ok": False, "phase": "step", "built": info["built"],
                    "build_seconds": info["build_seconds"],
                    "error": _diag(cap.text, *reports)[:_ERROR_LIMIT]}
        return {"ok": True, "phase": "step", "built": info["built"],
                "build_seconds": info["build_seconds"],
                "outputs": {k.name: str(v) for k, v in outs.items()}}

    def rule(self, guards: list, leaves: list, inputs: dict) -> dict:
        """One rule step: guards in order until one holds, then its leaf."""
        built, build_seconds, calls = 0, 0.0, 0
        taken = len(guards)
        for index, (key, text) in enumerate(guards):
            resp = self.outputs(key, text, inputs)
            calls += 1
            built += bool(resp.get("built"))
            build_seconds += float(resp.get("build_seconds") or 0.0)
            if not resp["ok"]:
                return dict(resp, part=index, calls=calls)
            if resp["outputs"].get(HIT) in ("1", "{ 1 }:bv[64]"):
                taken = index
                break
        key, text = leaves[taken]
        resp = self.outputs(key, text, inputs)
        calls += 1
        built += bool(resp.get("built"))
        build_seconds += float(resp.get("build_seconds") or 0.0)
        if not resp["ok"]:
            return dict(resp, part=len(guards) + taken, calls=calls)
        return {"ok": True, "phase": "step", "taken": taken, "calls": calls, "built_parts": built,
                "build_seconds": build_seconds, "outputs": resp["outputs"]}


def main() -> int:
    fd = int(os.environ.get("TAU_WORKER_RESULT_FD", RESULT_FD))
    try:
        import tau_native
        tau_module = tau_native.load_tau_module()
    except Exception as exc:
        _write_frame(fd, {"ok": False, "phase": "startup", "unavailable": True,
                          "error": f"native tau unavailable: {exc}"})
        return 0
    worker = _PartWorker(
        tau_module,
        int(os.environ.get("TAU_POLICY_CACHE_SIZE", DEFAULT_CAPACITY)),
        float(os.environ.get("TAU_POLICY_PIN_SECONDS", DEFAULT_PIN_SECONDS)),
    )
    stdin = sys.stdin.buffer
    while True:
        req = _read_frame(stdin)
        if req is None:
            return 0
        op = req.get("op")
        rid = req.get("request_id")
        try:
            if op == "build":
                body = worker.build(req.get("key", ""), req.get("text", ""), bool(req.get("probe")))
            elif op == "step":
                body = worker.outputs(req.get("key", ""), req.get("text", ""), req.get("inputs") or {})
            elif op == "rule":
                body = worker.rule(req.get("guards") or [], req.get("leaves") or [],
                                   req.get("inputs") or {})
            elif op == "stats":
                body = worker.stats()
            elif op == "close":
                _write_frame(fd, {"ok": True, "request_id": rid, "closing": True})
                return 0
            else:
                body = {"ok": False, "phase": "protocol", "error": f"unknown op {op!r}"}
        except Exception as exc:  # never let the loop die silently
            worker.healthy = False
            body = {"ok": False, "phase": "worker", "error": repr(exc)}
        body["request_id"] = rid
        body["state_revision"] = worker.state_revision
        body["session_healthy"] = worker.healthy
        _write_frame(fd, body)


if __name__ == "__main__":
    sys.exit(main())
