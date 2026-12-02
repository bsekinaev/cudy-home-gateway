"""Generate an optional PassWall2 script for offline inspection."""

import argparse
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile


ORIGINAL_SHA256 = "d856b03397465dbad5fca4914b99e24408df4d5e4dbe34fd5b046d8d58673c8b"
PROJECTED_SHA256 = "6fc335d49582efd94cad121ec11aa725be1d61689ca3d64f25219276d12e5d76"
ORIGINAL_SIZE = 6757
START = b"test_auto_switch() {\n"
END = b"start() {\n"
FRAGMENT = Path(__file__).with_name("bounded-switch.sh")


def render(original):
    if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA256:
        raise ValueError("unsupported vendor script SHA256")
    begin = original.index(START)
    end = original.index(END, begin)
    fragment = FRAGMENT.read_bytes().rstrip(b"\n") + b"\n\n"
    projected = original[:begin] + fragment + original[end:]
    if hashlib.sha256(projected).hexdigest() != PROJECTED_SHA256:
        raise ValueError("projected SHA256 mismatch")
    return projected


def write_projection(source, output):
    if not stat.S_ISREG(source.stat().st_mode) or source.stat().st_size != ORIGINAL_SIZE:
        raise ValueError("unsupported vendor input")
    with source.open("rb") as stream:
        projected = render(stream.read(ORIGINAL_SIZE + 1))
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as temporary:
        staged = Path(temporary.name)
        try:
            temporary.write(projected)
            temporary.flush()
            os.fsync(temporary.fileno())
        except BaseException:
            temporary.close()
            staged.unlink()
            raise
    try:
        # Publish the complete, non-executable projection only to a new path.
        os.link(staged, output)
    finally:
        staged.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="original vendor file")
    parser.add_argument("output", type=Path, help="new local file")
    args = parser.parse_args()
    try:
        write_projection(args.source, args.output)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(f"Projected SHA256 {PROJECTED_SHA256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
