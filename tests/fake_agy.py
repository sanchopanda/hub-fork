"""A stand-in for `agy -p= --input-format stream-json --output-format stream-json` (tests/test_agy_host.py).

Replays the turn recorded in tests/fixtures/agy_stream.jsonl for every user line. FAKE_AGY_LOG gets the argv and every
line read; FAKE_AGY_MODE: ok (default), tool (a tool step before the answer), noauth, quota, crash (exit in a turn),
interrupt (wait for an actual process interrupt).
"""
import json
import os
import signal
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MODE = os.environ.get("FAKE_AGY_MODE", "ok")
LOG = os.environ.get("FAKE_AGY_LOG")


def log(obj):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


if MODE == "interrupt":
    # Unlike a Python child of a background shell that inherited SIG_IGN, the simulated engine handles Ctrl+C.
    signal.signal(signal.SIGINT, signal.default_int_handler)
log({"argv": sys.argv[1:], "pid": os.getpid()})
events = [json.loads(line) for line in open(os.path.join(HERE, "fixtures", "agy_stream.jsonl"), encoding="utf-8")]
conv = sys.argv[sys.argv.index("--conversation") + 1] if "--conversation" in sys.argv else events[0]["conversation_id"]
turn = 0
if MODE == "noauth":
    sys.stderr.write("Error: authentication required. Run 'agy' to log in, then retry.\n")
    out({"event": "result", "result": {"conversation_id": conv, "status": "ERROR", "response": "",
                                       "error": "authentication failed or timed out", "duration_seconds": 0.1}})
    sys.exit(1)
out({**events[0], "conversation_id": conv})
for line in sys.stdin:
    msg = json.loads(line)
    log({"read": msg})
    turn += 1
    if MODE == "interrupt":
        threading.Event().wait()  # no result can race with the interrupt; Windows terminates the process instead
    if MODE == "crash":
        sys.stderr.write("fatal: something broke\n")
        sys.exit(3)
    if MODE == "quota":
        out({"event": "result", "result": {"conversation_id": conv, "status": "ERROR", "response": "",
                                           "error": "429 RESOURCE_EXHAUSTED: quota resets in 35m32s",
                                           "duration_seconds": 0.1}})
        continue
    if MODE == "slow" and turn == 1:
        time.sleep(float(os.environ.get("FAKE_AGY_SLOW", "1")))
    for ev in events[1:]:
        if ev["event"] == "step_update" and MODE == "tool" and ev["step_update"]["step_type"] == "user_input":
            out(ev)
            out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 5, "state": "ACTIVE",
                                                          "step_type": "tool", "tool_info": {"name": "run_command",
                                                                                              "parameters": {"cmd": "ls"}}}})
            out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 5, "state": "DONE",
                                                          "step_type": "tool", "tool_info": {"name": "run_command",
                                                                                              "output": "a.txt"}}})
            continue
        out(ev)
sys.exit(0)
