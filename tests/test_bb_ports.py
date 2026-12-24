"""bb-ports.sh must only stop processes that it started itself."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "platform" / "bb-ports.sh"
BASH = shutil.which("bash")

# Real processes, with `ss` faked from a "port pid" list, so no port is opened.
SCENARIO = r"""
set -u
cd "$1"; ROOT="$PWD"; export HOME="$ROOT/home" LISTEN="$ROOT/listen"
BIN="$HOME/.local/bin"; mkdir -p "$BIN" proj/backlog other platform/.state/pids
touch proj/backlog/config.yml
cat > "$BIN/ss" <<'SS'
#!/usr/bin/env bash
while read -r port pid; do
  kill -0 "$pid" 2>/dev/null && echo "LISTEN 0 1 127.0.0.1:$port 0.0.0.0:* users:((\"x\",pid=$pid,fd=3))"
done < "$LISTEN"
exit 0
SS
printf '#!/usr/bin/env bash\nsleep 30 & trap "kill $!; exit" TERM; wait\n' > "$BIN/backlog"
# Windows Python prints CRLF; strip it so the scenario also runs in Git Bash.
printf '#!/usr/bin/env bash\nset -o pipefail\n"%s" "$@" | tr -d "\\r"\n' "$PYTHON" > "$BIN/python3"
printf '#!/usr/bin/env bash\necho 000\n' > "$BIN/curl"
chmod +x "$BIN"/*
printf '{"bind_ip":"127.0.0.1","projects":[{"name":"p","path":"%s","group":"g","ui_port":45678}]}' "$ROOT/proj" > platform/ports.json
export AGENTDOCK_REGISTRY="platform/ports.json"
bb() { bash platform/bb-ports.sh "$@"; }
alive() { sleep 0.3; kill -0 "$1" 2>/dev/null && echo "$2=alive" || echo "$2=dead"; }

sleep 30 >/dev/null 2>&1 & foreign=$!
echo "45678 $foreign" > "$LISTEN"
out="$(bb start p)"; echo "$out" >&2
[[ "$out" == *"used by another program"* ]] && echo start=refused || echo start=accepted
echo "$foreign" > platform/.state/pids/p.browser.pid
bb stop p > /dev/null; alive $foreign foreign
kill $foreign 2>/dev/null

(cd other && exec bash "$BIN/backlog" browser --port 45678 --no-open) >/dev/null 2>&1 & elsewhere=$!
echo "45678 $elsewhere" > "$LISTEN"; sleep 0.5
bb stop p > /dev/null; alive $elsewhere elsewhere
kill $elsewhere 2>/dev/null

(cd proj && exec bash "$BIN/backlog" browser --port 45678 --no-open) >/dev/null 2>&1 & own=$!
echo "45678 $own" > "$LISTEN"; sleep 0.5
bb stop p > /dev/null; alive $own own
kill $own 2>/dev/null
exit 0
"""


def usable_bash():
    if not BASH:
        return False
    try:
        return subprocess.run([BASH, "-c", "test -r /proc/$$/cmdline"],
                              capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(usable_bash(), "needs bash with /proc")
class OwnershipTests(unittest.TestCase):
    def test_only_own_processes_are_stopped(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "platform").mkdir()
            shutil.copy(SCRIPT, root / "platform")
            # A file, not -c: Windows argument quoting mangles backslashes.
            (root / "scenario.sh").write_bytes(SCENARIO.encode())
            env = dict(os.environ, PYTHON=Path(sys.executable).as_posix())
            out = subprocess.run([BASH, (root / "scenario.sh").as_posix(), root.as_posix()],
                                 env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.split(),
                         ["start=refused", "foreign=alive", "elsewhere=alive", "own=dead"],
                         out.stderr)


if __name__ == "__main__":
    unittest.main()
