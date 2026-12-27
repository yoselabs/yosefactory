"""Write a fake run's event file over time, with a silent stretch in the middle, to watch `follow.py` against (no model, no cost).

    python ui/tools/fake_run.py /tmp/run.jsonl [--silent 12]
"""

import argparse
import json
import time


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--silent", type=float, default=12, help="seconds of silence in the middle of the run")
    a = ap.parse_args()
    f = open(a.path, "a", encoding="utf-8")  # noqa: SIM115

    def w(type_: str, **kw: object) -> None:
        f.write(json.dumps({"at": time.time(), "type": type_, "node": "implement", "attempt": 1, **kw}) + "\n")
        f.flush()

    w("node", state="start")
    w("start", model="sonnet-5.5", pid=1)
    time.sleep(1)
    w("tool", id="t1", text="rg -n max_retry packages/", done=False)
    time.sleep(0.5)
    w("tool", id="t1", text="rg -n max_retry packages/", done=True, ok=True, exit=0, ms=500, out="packages/a.py:3: max_retry = 5\n")
    w("tokens", input=3000, cached=2500, output=120, cache_write=300)  # no context window or compactions: those stay unknown
    time.sleep(a.silent)  # no command running and nothing said: the run reads working, then quiet, then maybe stuck
    w("tool", id="t2", text="just test", done=False)
    time.sleep(2)
    w("tool", id="t2", text="just test", done=True, ok=False, exit=1, ms=2000, out="tests/a.py ... ok\nFAILED tests/b.py\n")
    w("assistant", text="One test failed; fixing it.")
    w("end", status="done", cost_usd=0.0321)
    w("node", state="end", ok=True)


if __name__ == "__main__":
    main()
