import argparse
import sys

from .render import render


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="brief2reel",
        description="Turn a JSON brief into a cinematic vertical (or any-ratio) reel — ffmpeg + Pillow, no paid APIs.")
    ap.add_argument("brief", help="path to a brief .json")
    ap.add_argument("-o", "--out", default="reel.mp4", help="output mp4 (default: reel.mp4)")
    ap.add_argument("--no-verify", action="store_true", help="skip the post-render probe/checks")
    args = ap.parse_args(argv)
    try:
        render(args.brief, args.out, verify=not args.no_verify)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
