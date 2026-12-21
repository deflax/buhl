"""Project information shown when the daemon starts or a client connects."""

from pathlib import Path
import re
import subprocess

from vcpi._branding import DISPLAY_NAME, SERVER_NAME
from vcpi.presentation.logo import LOGO
from vcpi.resources import repo_root


_DAEMON_LOGO = r"""
                                 ███
                                ░░░
 █████ █████  ██████  ████████  ████
░░███ ░░███  ███░░███░░███░░███░░███
 ░███  ░███ ░███ ░░░  ░███ ░███ ░███
 ░░███ ███  ░███  ███ ░███ ░███ ░███
  ░░█████   ░░██████  ░███████  █████
   ░░░░░     ░░░░░░   ░███░░░  ░░░░░
                      ░███
                      █████
                     ░░░░░
""".strip("\n")


def _read_build_revision(root: Path, *, snapshot: bool) -> str | None:
    try:
        if snapshot:
            revision = (root / ".vcpi-revision").read_text(encoding="ascii").strip()
        else:
            revision = subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
                stderr=subprocess.DEVNULL, text=True, timeout=1,
            ).strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision):
        return None
    return revision


def _build_startup_info(root: Path) -> tuple[str, str | None]:
    snapshot = not (root / ".git").exists()
    revision = _read_build_revision(root, snapshot=snapshot)
    label = revision or "unknown"
    if revision and snapshot:
        label += " (image snapshot; may include local changes)"
    info = (
        f"Revision: {label}\n"
        "License: AGPL-3.0 (see LICENSE); no warranty.\n"
        "Source: https://github.com/deflax/buhl"
    )
    return info, revision[:7] if revision else None


# Capture the checkout the daemon loaded, not a later HEAD or the client's checkout.
_STARTUP_INFO, SHORT_REVISION = _build_startup_info(repo_root())
STARTUP_BANNER = (
    f"{LOGO}\n\n{DISPLAY_NAME} - Performance console for the {SERVER_NAME} audio host\n{_STARTUP_INFO}"
)
DAEMON_STARTUP_BANNER = (
    f"{_DAEMON_LOGO}\n\n{SERVER_NAME} - Live audio host for patches, decks, and looping\n{_STARTUP_INFO}"
)
