from __future__ import annotations

import argparse
import fcntl
import os
import signal
import sys

from . import __app_name__, __version__
from .collectors import system_diagnostics
from .config import ConfigStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sihiza-hud",
        description=f"{__app_name__} v{__version__} — Minimalist Linux Desktop & Cloud Monitor",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"{__app_name__} {__version__}",
    )
    parser.add_argument(
        "--mode",
        choices=("unified", "split"),
        default=None,
        help="Override window mode (unified or split)",
    )
    parser.add_argument(
        "--config",
        dest="config_dir",
        default=None,
        help="Custom configuration directory (default: ~/.config/sihiza-hud)",
    )
    parser.add_argument(
        "--settings",
        action="store_true",
        help="Open the Preferences window immediately on startup",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run system & dependency diagnostics and exit",
    )
    return parser


def run_check() -> int:
    print(f"{__app_name__} v{__version__} — System Diagnostics")
    print("-" * 52)
    all_ok = True
    for name, ok, detail in system_diagnostics():
        status = "OK" if ok else "WARN"
        if not ok and name in ("Gtk 3.0", "GLib"):
            all_ok = False
        print(f"  [{status:4}] {name:<24} {detail}")
    return 0 if all_ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check:
        return run_check()

    lock_dir = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    lock_path = os.path.join(lock_dir, "sihiza-hud.lock")
    lock_fd = open(lock_path, "w")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"{__app_name__} is already running.", file=sys.stderr)
        return 0

    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    from .ui import HudController

    cfg = ConfigStore(args.config_dir)
    controller = HudController(
        cfg,
        mode_override=args.mode,
        open_settings_on_start=args.settings,
    )

    def _handle_sig(_signum, _frame):
        GLib.idle_add(controller.quit)

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
