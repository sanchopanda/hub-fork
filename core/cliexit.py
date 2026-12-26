"""How a `hub` command ends (bin/hub): its exit code, and the state it read left to the end of the process."""
import gc
import sys


def run(main, rejected):
    """main(), then the exit: 1 when the core refused a fact of a command that would end well (rejected, filled as it
    goes) - it did not do what it claims.

    What the command holds goes with the process, not object by object: the interpreter's last collection went over the
    whole state to free it, 0.3 s after the answer on a 64 MB state. Only that is skipped (a __del__ of what
    only it would free is not called): the atexit functions run and the output is flushed as ever, unlike with os._exit."""
    try:
        main()
    except SystemExit as e:
        if not rejected or e.code not in (None, 0):
            raise
    finally:
        gc.freeze()
    sys.exit(1 if rejected else 0)
