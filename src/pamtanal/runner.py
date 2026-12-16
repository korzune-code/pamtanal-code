"""One clip run, from package to output folder: what both the command line and the window do."""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import __version__
from .audio import Cancelled, write_audio
from .clips import ClipSpec, build_clips
from .package import GROUPS, RELEASE_KINDS, load_package


@dataclass
class RunOptions:
    spec: ClipSpec = ClipSpec()
    groups: tuple[str, ...] = GROUPS
    kinds: tuple[str, ...] = RELEASE_KINDS
    exhaustive_only: bool = True
    positive_only: bool = False
    audio: bool = True
    fmt: str = "flac"
    overwrite: bool = False
    workers: int | None = None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _csv(df, path: Path) -> None:
    df.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")


def generate(package_dir, out_dir, opt: RunOptions = RunOptions(), log: Callable[[str], None] = print,
             progress: Callable[[int, int], None] | None = None,
             cancel: threading.Event | None = None) -> dict:
    """Build the clips of the package in *package_dir* and write them to *out_dir*.

    Raises ``PackageError`` or ``ValueError`` when the package cannot be used, and
    ``Cancelled`` when *cancel* is set while the audio is written (the clips already on disk
    stay, and a new run resumes from them). Returns the content of ``settings.json``.
    """
    out = Path(out_dir)
    log(f"Reading {package_dir} ...")
    pkg = load_package(package_dir)
    res = build_clips(pkg, opt.spec, kinds=opt.kinds, groups=opt.groups,
                      exhaustive_only=opt.exhaustive_only, positive_only=opt.positive_only)
    log(f"{res.grid['recording'].nunique():,} recordings, {len(res.labels):,} clips, {len(res.classes)} codes")
    out.mkdir(parents=True, exist_ok=True)
    labels = res.labels
    if opt.audio:
        log(f"Writing audio to {out / 'audio'} ...")
        cut = write_audio(pkg, res.grid, opt.spec.length, out / "audio", opt.fmt, opt.overwrite,
                          opt.workers, progress, cancel)
        labels = labels.join(cut.set_index("clip_id")[["audio_path", "padded_s"]], on="clip_id")
        cols = list(labels.columns)
        at = cols.index("end_s") + 1
        cols[at:at] = [cols.pop(cols.index("audio_path")), cols.pop(cols.index("padded_s"))]
        labels = labels[cols]
        log(f"{cut.attrs['written']:,} audio files written, {len(cut) - cut.attrs['written']:,} already there")
    _csv(labels, out / "clips.csv")
    _csv(res.classes, out / "classes.csv")
    _csv(res.unplaced.drop(columns=["group"], errors="ignore"), out / "unplaced.csv")
    settings = {
        "tool": "pamtanal-clips", "version": __version__,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "package": {"name": pkg.name, "version": pkg.version, "root": str(pkg.root.resolve()),
                    "annotations_sha256": _sha256(pkg.root / "tables" / "annotations.csv")},
        "rule": opt.spec.as_dict(),
        "selection": {"groups": list(opt.groups), "kinds": list(opt.kinds),
                      "exhaustive_only": opt.exhaustive_only, "positive_only": opt.positive_only},
        "audio": {"format": opt.fmt} if opt.audio else None,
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
    log(f"{c['recordings']:,} recordings -> {c['clips']:,} clips of {opt.spec.length:g} s "
        f"({c['clips_with_a_label']:,} with at least one of {c['codes']} codes); "
        f"{c['annotations_in_no_clip']:,} annotations fall in no clip (see unplaced.csv)")
    if res.dropped_recordings:
        log(f"note: {res.dropped_recordings} recordings with exhaustive = false left out")
    log(f"Written to {out}")
    return settings


__all__ = ["Cancelled", "RunOptions", "generate"]
