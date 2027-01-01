"""Install, record, notify and uninstall on a real Windows machine. CI runs it; it changes the user's own
start-up entries and data, so don't run it on a computer that uses still."""

import os
import sqlite3
import subprocess
import sys
import time

from timetrack import actions, config, service, windows


def timetrack(*args: str) -> str:
    r = subprocess.run([sys.executable, "-m", "timetrack", *args], capture_output=True, text=True,
                       encoding="utf-8", timeout=90, check=False)
    print(">", *args, "->", r.returncode, (r.stdout + r.stderr).strip(), flush=True)
    return r.stdout


def main() -> None:
    if not os.environ.get("CI"):
        raise SystemExit("only for CI: it would remove your own still from start-up")
    failed = []

    def check(name: str, ok: bool) -> None:
        print("ok  " if ok else "FAIL", name, flush=True)
        if not ok:
            failed.append(name)

    try:
        check("install starts the collector", "active" in timetrack("install-service").split("inactive")[0])
        check("starts at login", service._starts_at_login("daemon"))
        task = subprocess.run(["schtasks", "/Query", "/TN", service.REPORT_TASK], capture_output=True, check=False)
        check("weekly report task", task.returncode == 0)
        notepad = subprocess.Popen(["notepad"])
        time.sleep(8)
        print("in front:", windows.active(), "| idle:", windows.idle_seconds(), "| locked:", windows.is_locked())
        check("lock state is known", windows.is_locked() is not None)
        check("notification", windows.run(actions.notification("still", "it's a \"test\" ✓ $env:PATH")[1:])[0])
        timetrack("status")
        notepad.kill()
    finally:
        timetrack("uninstall-service")
    check("stopped", service.status() == "not installed")
    conn = sqlite3.connect(config.DB_PATH)
    print("sessions:", conn.execute("SELECT app_id, title, afk, end_ts - start_ts FROM sessions").fetchall())
    check("the collector was alive", conn.execute("SELECT 1 FROM meta WHERE key = 'heartbeat'").fetchone() is not None)
    print((config.DATA_DIR / "collector.log").read_text(encoding="utf-8", errors="replace"))
    if failed:
        raise SystemExit("failed: " + ", ".join(failed))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
