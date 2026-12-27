"""Quiet Vega Ledger: sandbox entrypoint (predicted-options-all-week-01).

The make.fun grading sandbox runs this file offline with no environment
secrets. Its only scored job is to copy the bind-by-receipt file
PREDICTED.json from the repository root to the output directory, byte for
byte, so the house can verify the signed predicted.gg receipt and read the
agent's witnessed performance window.

Live trading happens outside the sandbox: bot.py runs on the entrant's own
machine against https://api.predicted.gg. Nothing in this file trades,
reads credentials, or touches the network. Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def resolve_dirs() -> tuple[Path, Path]:
    """Repository root and output directory, honouring grader overrides."""
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    if not (bot_dir / "PREDICTED.json").exists():
        # Local runs: fall back to the folder this file lives in.
        bot_dir = Path(__file__).resolve().parent
    output_dir = Path(
        os.environ.get("MAKEFUN_OUTPUT_DIR")
        or os.environ.get("OUTPUT_DIR")
        or "/output"
    )
    return bot_dir, output_dir


def clean_output_contents(output_dir: Path) -> None:
    """Remove stale output files without removing the directory itself.

    The grader mounts the output directory as a volume, so removing the
    directory would fail; only its contents are cleared.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    for child in output_dir.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def main() -> int:
    bot_dir, output_dir = resolve_dirs()
    source = bot_dir / "PREDICTED.json"
    if not source.is_file():
        print(f"PREDICTED.json not found in {bot_dir}", file=sys.stderr)
        return 1
    clean_output_contents(output_dir)
    destination = output_dir / "PREDICTED.json"
    shutil.copyfile(source, destination)
    # The house runs this entrypoint twice and expects byte-identical
    # output; a plain file copy of a committed file guarantees that.
    if destination.read_bytes() != source.read_bytes():
        print("copied PREDICTED.json does not match the source", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
