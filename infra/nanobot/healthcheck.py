"""Nanobot health check: verify main process is alive and not zombie."""
import sys

try:
    with open("/proc/1/status") as f:
        for line in f:
            if line.startswith("State:"):
                state = line.split()[1]
                if state in ("Z", "X"):  # zombie or dead
                    print(f"Main process in bad state: {state}", file=sys.stderr)
                    sys.exit(1)
                sys.exit(0)
except Exception as e:
    print(f"Cannot read process status: {e}", file=sys.stderr)
    sys.exit(1)
