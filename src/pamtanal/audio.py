"""Cut the clips of a clip grid out of the package's FLAC files.

Samples are copied as integers, so a clip holds exactly the samples of the recording. A clip
that runs past the end of the file (the duration was rounded up, e.g. 59.99 s -> 60.0 s) is
padded with silence to its full length, and the padding is reported in ``padded_s``.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import soundfile as sf

FORMATS = {"flac": "FLAC", "wav": "WAV"}


class Cancelled(RuntimeError):
    """The run was stopped by the user; clips already written are kept."""


def _cut_one(src: Path, clips: pd.DataFrame, length: float, out_dir: Path, fmt: str, overwrite: bool,
             cancel=None):
    padded = np.zeros(len(clips))
    written = 0
    with sf.SoundFile(src) as f:
        sr, subtype = f.samplerate, f.subtype
        frames = int(round(length * sr))
        for i, (cid, start) in enumerate(zip(clips["clip_id"], clips["start_s"])):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            dst = out_dir / f"{cid}.{fmt}"
            first = int(round(start * sr))
            avail = max(0, min(frames, f.frames - first))
            padded[i] = (frames - avail) / sr
            if dst.exists() and not overwrite:
                continue
            f.seek(min(first, f.frames))
            x = f.read(avail, dtype="int32", always_2d=True)
            if avail < frames:
                x = np.vstack([x, np.zeros((frames - avail, x.shape[1]), dtype=x.dtype)])
            tmp = dst.with_suffix(f".part.{fmt}")
            sf.write(tmp, x, sr, subtype=subtype, format=FORMATS[fmt])  # same bit depth as the source
            tmp.replace(dst)
            written += 1
    return padded, written


def write_audio(pkg, grid: pd.DataFrame, length: float, out_dir: str | Path, fmt: str = "flac",
                overwrite: bool = False, workers: int | None = None, progress=None, cancel=None) -> pd.DataFrame:
    """Write every clip of *grid* to ``out_dir/<station>/<clip_id>.<fmt>``.

    Existing files are kept unless *overwrite*, so an interrupted run can be resumed. Returns
    *grid* with ``audio_path`` (relative to *out_dir*) and ``padded_s`` added. *progress* is
    called as ``progress(recordings_done, recordings_total)``; setting the ``threading.Event``
    *cancel* stops the run with ``Cancelled``.
    """
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {sorted(FORMATS)}")
    out_dir = Path(out_dir)
    g = grid.reset_index(drop=True).copy()
    g["padded_s"] = 0.0
    station_of = pkg.recordings.set_index("recording")["station"]
    jobs = []
    for rec, idx in g.groupby("recording", sort=False).groups.items():
        st = station_of[rec]
        d = out_dir / st
        d.mkdir(parents=True, exist_ok=True)
        jobs.append((idx, pkg.audio_path(st, rec), d))
    total = 0
    if progress:
        progress(0, len(jobs))
    ex = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = [(idx, ex.submit(_cut_one, src, g.loc[idx], length, d, fmt, overwrite, cancel))
                for idx, src, d in jobs]
        for n, (idx, fut) in enumerate(futs, 1):
            padded, written = fut.result()
            g.loc[idx, "padded_s"] = np.round(padded, 6)
            total += written
            if progress:
                progress(n, len(futs))
    finally:
        ex.shutdown(wait=True, cancel_futures=True)
    g["audio_path"] = g["station"] + "/" + g["clip_id"] + f".{fmt}"
    g.attrs["written"] = total
    return g
