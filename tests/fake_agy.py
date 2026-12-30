"""A stand-in for `agy -p= --input-format stream-json --output-format stream-json` (tests/test_agy_host.py).

Replays the turn recorded in tests/fixtures/agy_stream.jsonl for every user line. FAKE_AGY_LOG gets the argv and every
line read; FAKE_AGY_MODE: ok (default), tool (a tool step before the answer), noauth, quota, crash (exit in a turn),
interrupt (wait for an actual process interrupt), nohooks (SessionStart hooks do not run).

What the model gets is logged as {"model": [texts]}, cut as agy 1.6.2 cuts it (stand with a fake Gemini API): the text of one
user message with agy's own wrapper — 192000 bytes of UTF-8, a system message a SessionStart hook injects — 49152 bytes;
the tail is replaced with "<truncated N bytes>". The hook runs once per conversation, at its first message.
"""
import json
import os
import signal
import subprocess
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


def cut(text, limit):
    data = text.encode()
    return text if len(data) <= limit else data[:limit].decode("utf-8", "ignore") + f"\n<truncated {len(data) - limit} bytes>"


def session_start():
    """The texts the SessionStart hooks of the added folder inject (command, working folder and output — agy's contract)."""
    folder = os.path.join(sys.argv[sys.argv.index("--add-dir") + 1], ".agents") if "--add-dir" in sys.argv else ""
    try:
        with open(os.path.join(folder, "hooks.json"), encoding="utf-8") as f:
            groups = json.load(f)
    except OSError:
        return []
    texts = []
    for hook in [h for g in groups.values() for h in g.get("SessionStart", [])]:
        got = subprocess.run(hook["command"], shell=True, cwd=folder, input=b"{}", stdout=subprocess.PIPE).stdout
        texts += [s["systemMessage"]["systemMessage"] for s in json.loads(got)["injectSteps"]]
    return texts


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
if MODE in ("bad_model", "bad_model_and_not_found") and "--model" in sys.argv:
    bad = sys.argv[sys.argv.index("--model") + 1]
    err = (f'invalid model selection (--model "{bad}" --effort ""): '
           f'model {bad} is not recognized as a known model or custom model in settings\n'
           'Available models:\n  Gemini Helium (Medium)\n  Gemini Hydrogen (Medium)')
    sys.stderr.write("error: " + err + "\n")
    out({"event": "result", "result": {"conversation_id": "", "status": "ERROR", "response": "",
                                       "error": err, "duration_seconds": 0.1, "num_turns": 0}})
    sys.exit(1)
if MODE in ("not_found_resume", "bad_model_and_not_found") and "--conversation" in sys.argv:
    err = f'conversation "{conv}" not found'
    sys.stderr.write("error: " + err + "\n")
    out({"event": "result", "result": {"conversation_id": conv, "status": "ERROR", "response": "",
                                       "error": err, "duration_seconds": 0.1, "num_turns": 0}})
    sys.exit(1)
out({**events[0], "conversation_id": conv})
for line in sys.stdin:
    msg = json.loads(line)
    log({"read": msg})
    turn += 1
    injected = session_start() if turn == 1 and "--conversation" not in sys.argv and MODE != "nohooks" else []
    log({"model": [cut("<USER_REQUEST>\n" + msg["message"]["content"] + "\n</USER_REQUEST>" + " " * 400, 192000),
                   *(cut("<SYSTEM_MESSAGE>\n" + t + " " * 230, 49152) for t in injected)]})
    if MODE == "interrupt":
        threading.Event().wait()  # no result can race with the interrupt; Windows terminates the process instead
    if MODE == "crash":
        sys.stderr.write("fatal: something broke\n")
        sys.exit(3)
    if MODE == "not_found_404_turn" and "--conversation" in sys.argv:
        sys.stderr.write(
            'error: NOT_FOUND (code 404): Requested entity was not found.\n'
            'AGY_ERROR: {"short_error":"NOT_FOUND (code 404): Requested entity was not found.",'
            '"status":"NOT_FOUND","error_code":404,"code_kind":"http","retryable":false}\n'
        )
        sys.exit(1)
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
        if ev["event"] == "step_update" and ev["step_update"]["step_type"] == "user_input":
            for i, _ in enumerate(injected):
                out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 100 + i, "state": "DONE",
                                                              "step_type": "system_message"}})
sys.exit(0)
