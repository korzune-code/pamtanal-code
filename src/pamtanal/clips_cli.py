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
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .audio import write_audio
from .clips import ClipSpec, build_clips
from .package import GROUPS, RELEASE_KINDS, PackageError, load_package


def _list(value: str, allowed) -> tuple[str, ...]:
    items = tuple(v.strip().lower() for v in value.split(",") if v.strip())
    bad = [v for v in items if v not in allowed]
    if bad or not items:
        raise argparse.ArgumentTypeError(f"choose from {', '.join(allowed)} (comma-separated)")
    return items


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pamtanal-clips", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="Defaults reproduce the 3-s clips of the paper (Figures 3-4, "
                                       "Supplementary Table 1).")
    p.add_argument("package", type=Path, help="package root, the folder with datapackage.json")
    p.add_argument("out", type=Path, help="output folder (created if needed)")
    g = p.add_argument_group("clip rule")
    g.add_argument("--length", type=float, default=3.0, help="clip length, s (default 3)")
    g.add_argument("--hop", type=float, default=None, help="start-to-start distance, s (default: the length)")
    g.add_argument("--min-overlap", type=float, default=0.0,
                   help="minimum overlap for presence, s (default 0: any overlap)")
    g.add_argument("--round-decimals", default="1",
                   help="decimals the durations are rounded to before clipping (default 1; 'none' to keep)")
    f = p.add_argument_group("selection")
    f.add_argument("--groups", type=lambda v: _list(v, GROUPS), default=GROUPS,
                   help=f"groups to label (default all: {','.join(GROUPS)})")
    f.add_argument("--kinds", type=lambda v: _list(v, RELEASE_KINDS), default=RELEASE_KINDS,
                   help=f"kinds to label (default all: {','.join(RELEASE_KINDS)})")
    f.add_argument("--all-recordings", action="store_true",
                   help="keep recordings with exhaustive = false (none in the release)")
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
    try:
        spec = ClipSpec(length=args.length, hop=args.hop, min_overlap=args.min_overlap, round_decimals=rd)
        pkg = load_package(args.package)
        res = build_clips(pkg, spec, kinds=args.kinds, groups=args.groups,
                          exhaustive_only=not args.all_recordings, positive_only=args.positive_only)
    except (PackageError, ValueError) as e:
        print(f"pamtanal-clips: {e}", file=sys.stderr)
        return 2

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    labels = res.labels
    if not args.no_audio:
        def progress(n, total):
            if n == total or n % 100 == 0:
                print(f"\r  audio: {n}/{total} recordings", end="", flush=True)
        cut = write_audio(pkg, res.grid, spec.length, out / "audio", args.format, args.overwrite,
                          args.workers, progress)
        print()
        labels = labels.join(cut.set_index("clip_id")[["audio_path", "padded_s"]], on="clip_id")
        first = labels.columns.get_loc("end_s") + 1
        cols = list(labels.columns)
        cols[first:first] = [cols.pop(cols.index("audio_path")), cols.pop(cols.index("padded_s"))]
        labels = labels[cols]
    labels.to_csv(out / "clips.csv", index=False, encoding="utf-8", lineterminator="\n")
    res.classes.to_csv(out / "classes.csv", index=False, encoding="utf-8", lineterminator="\n")
    res.unplaced.drop(columns=["group"], errors="ignore").to_csv(
        out / "unplaced.csv", index=False, encoding="utf-8", lineterminator="\n")
    settings = {
        "tool": "pamtanal-clips", "version": __version__,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "package": {"name": pkg.name, "version": pkg.version, "root": str(pkg.root.resolve()),
                    "annotations_sha256": _sha256(pkg.root / "tables" / "annotations.csv")},
        "rule": spec.as_dict(),
        "selection": {"groups": list(args.groups), "kinds": list(args.kinds),
                      "exhaustive_only": not args.all_recordings, "positive_only": args.positive_only},
        "audio": None if args.no_audio else {"format": args.format},
        "counts": {
            "recordings": int(res.grid["recording"].nunique()),
            "recordings_left_out_not_exhaustive": res.dropped_recordings,
            "clips": int(len(labels)),
            "clips_with_a_label": int((labels["n_labels"] > 0).sum()),
            "codes": int(len(res.classes)),
            "annotations_in_no_clip": int(len(res.unplaced)),
        },
    }
    (out / "settings.json").write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    c = settings["counts"]
    print(f"{c['recordings']:,} recordings -> {c['clips']:,} clips of {spec.length:g} s "
          f"({c['clips_with_a_label']:,} with at least one of {c['codes']} codes); "
          f"{c['annotations_in_no_clip']:,} annotations fall in no clip (see unplaced.csv)")
    if res.dropped_recordings:
        print(f"note: {res.dropped_recordings} recordings with exhaustive = false left out")
    print(f"written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
