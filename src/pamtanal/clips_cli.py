"""pamtanal-clips: regenerate the fixed-length clips of the PAMtanal paper from the package.

    pamtanal-clips PACKAGE OUT                       # 3-s clips, tables + audio
    pamtanal-clips PACKAGE OUT --no-audio            # tables only
    pamtanal-clips PACKAGE OUT --length 5 --hop 2.5 --min-overlap 0.5 --groups birds

Writes to OUT:
    clips.csv       one row per clip, one 0/1 column per species code
    classes.csv     one row per code: name, kind, group, taxonomy, annotations, clips
    unplaced.csv    annotations that fall in no clip (in the final piece shorter than a clip)
    settings.json   the parameters, the package and the tool version, to cite with the clips
    audio/<STATION>/<clip_id>.flac
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .clips import ClipSpec
from .package import GROUPS, RELEASE_KINDS, PackageError
from .runner import RunOptions, generate


def _list(value: str, allowed) -> tuple[str, ...]:
    items = tuple(v.strip().lower() for v in value.split(",") if v.strip())
    bad = [v for v in items if v not in allowed]
    if bad or not items:
        raise argparse.ArgumentTypeError(f"choose from {', '.join(allowed)} (comma-separated)")
    return items


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pamtanal-clips",
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Defaults reproduce the 3-s clips of the paper (Figures 3-4, Supplementary Table 1).",
    )
    p.add_argument("package", type=Path, help="package root, the folder with datapackage.json")
    p.add_argument("out", type=Path, help="output folder (created if needed)")
    g = p.add_argument_group("clip rule")
    g.add_argument("--length", type=float, default=3.0, help="clip length, s (default 3)")
    g.add_argument("--hop", type=float, default=None, help="start-to-start distance, s (default: the length)")
    g.add_argument(
        "--min-overlap", type=float, default=0.0, help="minimum overlap for presence, s (default 0: any overlap)"
    )
    g.add_argument(
        "--round-decimals",
        default="1",
        help="decimals the durations are rounded to before clipping (default 1; 'none' to keep)",
    )
    f = p.add_argument_group("selection")
    f.add_argument(
        "--groups",
        type=lambda v: _list(v, GROUPS),
        default=GROUPS,
        help=f"groups to label (default all: {','.join(GROUPS)})",
    )
    f.add_argument(
        "--kinds",
        type=lambda v: _list(v, RELEASE_KINDS),
        default=RELEASE_KINDS,
        help=f"kinds to label (default all: {','.join(RELEASE_KINDS)})",
    )
    f.add_argument(
        "--all-recordings", action="store_true", help="keep recordings with exhaustive = false (none in the release)"
    )
    f.add_argument("--positive-only", action="store_true", help="only clips with at least one label")
    a = p.add_argument_group("audio")
    a.add_argument("--no-audio", action="store_true", help="write the tables only")
    a.add_argument("--format", choices=("flac", "wav"), default="flac")
    a.add_argument("--overwrite", action="store_true", help="rewrite clips already on disk")
    a.add_argument("--workers", type=int, default=None, help="parallel recordings (default: CPU count)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    rd = None if str(args.round_decimals).lower() == "none" else int(args.round_decimals)

    def progress(n, total):
        if n and (n == total or n % 100 == 0):
            print(f"\r  audio: {n:,}/{total:,} recordings", end="\n" if n == total else "", flush=True)

    try:
        opt = RunOptions(
            spec=ClipSpec(length=args.length, hop=args.hop, min_overlap=args.min_overlap, round_decimals=rd),
            groups=args.groups,
            kinds=args.kinds,
            exhaustive_only=not args.all_recordings,
            positive_only=args.positive_only,
            audio=not args.no_audio,
            fmt=args.format,
            overwrite=args.overwrite,
            workers=args.workers,
        )
        generate(args.package, args.out, opt, log=print, progress=progress)
    except (PackageError, ValueError) as e:
        print(f"pamtanal-clips: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\npamtanal-clips: interrupted; run again to resume (clips on disk are kept)", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
