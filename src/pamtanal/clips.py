"""The fixed-length clip rule of the PAMtanal paper (Methods, *3-s clips*).

Defaults reproduce the paper:

* each recording is divided into consecutive clips of ``length`` seconds starting at 0 s,
  one every ``hop`` seconds (``hop = length``: no overlap, 20 clips per one-minute recording);
* recording durations are rounded to ``round_decimals`` decimals (0.1 s) before the division,
  and a final piece shorter than ``length`` is not a clip;
* a taxon is present in a clip when one of its annotations overlaps the clip by more than
  zero and by at least ``min_overlap`` seconds; an annotation shorter than
  ``2 * min_overlap`` needs to overlap the clip by half its own duration instead. With the
  default ``min_overlap = 0`` any overlap counts, so an annotation that crosses a clip
  boundary marks both clips.

Presence is keyed on ``species_code``, which maps one to one to ``scientific_name`` in the
release (Supplementary Table 3); unidentified birds and anurans keep their own codes.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from .package import GROUPS, IDENTIFIED_KINDS, RELEASE_KINDS, group_of, stem

EPS = 1e-9


@dataclass(frozen=True)
class ClipSpec:
    length: float = 3.0
    hop: float | None = None  # None: same as length (no overlap)
    min_overlap: float = 0.0
    round_decimals: int | None = 1  # None: use the durations as published

    def __post_init__(self):
        if self.length <= 0:
            raise ValueError("clip length must be positive")
        if self.hop is not None and self.hop <= 0:
            raise ValueError("hop must be positive")
        if self.min_overlap < 0:
            raise ValueError("min_overlap cannot be negative")

    @property
    def step(self) -> float:
        return self.length if self.hop is None else self.hop

    def as_dict(self) -> dict:
        d = asdict(self)
        d["hop"] = self.step
        return d


def clip_durations(durations: pd.Series, spec: ClipSpec) -> pd.Series:
    """Durations as used for clipping (rounded as the spec says)."""
    d = durations.astype(float)
    return d.round(spec.round_decimals) if spec.round_decimals is not None else d


def n_clips(durations, spec: ClipSpec) -> np.ndarray:
    """Number of whole clips in each (already rounded) duration."""
    d = np.asarray(durations, dtype=float)
    n = np.floor((d - spec.length) / spec.step + EPS).astype(np.int64) + 1
    return np.where(d + EPS >= spec.length, n, 0)


def clip_grid(recordings: pd.DataFrame, spec: ClipSpec) -> pd.DataFrame:
    """Every clip of every recording, empty or not, in recording order.

    Columns: ``clip_id, recording, station, site, clip, start_s, end_s`` plus ``exhaustive`` and
    ``reviewed`` when the recordings table has them.
    """
    rec = recordings.reset_index(drop=True)
    n = n_clips(clip_durations(rec["duration_s"], spec), spec)
    idx = np.repeat(np.arange(len(rec)), n)
    k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    start = k * spec.step
    keep = [c for c in ("recording", "station", "site", "exhaustive", "reviewed") if c in rec]
    g = rec.loc[idx, keep].reset_index(drop=True)
    g.insert(1, "clip", k.astype(np.int64))
    g.insert(2, "start_s", np.round(start, 6))
    g.insert(3, "end_s", np.round(start + spec.length, 6))
    ms = pd.Series(np.round(start * 1000).astype(np.int64), index=g.index).astype(str).str.zfill(7)
    g.insert(0, "clip_id", g["recording"].map(stem) + "_" + ms)  # stem + start in ms
    return g


def select_annotations(annotations: pd.DataFrame, kinds=RELEASE_KINDS, groups=GROUPS) -> pd.DataFrame:
    """Annotations of the given kinds and analysis groups, with a ``group`` column added."""
    a = annotations[annotations["kind"].isin(kinds)].copy()
    a["group"] = group_of(a["kind"], a["class"])
    unknown = a[a["group"].eq("")]
    if len(unknown):
        codes = sorted(set(unknown["species_code"]))[:10]
        raise ValueError(f"{len(unknown)} annotations have no class to assign a group (codes: {codes})")
    return a[a["group"].isin(groups)]


def presence(annotations: pd.DataFrame, recordings: pd.DataFrame, spec: ClipSpec = ClipSpec()):
    """Which codes are present in which clip.

    Returns ``(present, unplaced)``: ``present`` has one row per (recording, clip, species_code)
    with ``kind`` and ``group``; ``unplaced`` lists the annotations that touch no clip (those
    lying entirely in the final piece shorter than a clip).
    """
    dur = clip_durations(recordings.set_index("recording")["duration_s"], spec)
    if not dur.index.is_unique:
        raise ValueError("recording names are not unique in recordings.csv")
    a = annotations.reset_index(drop=True)
    missing = set(a["recording"]) - set(dur.index)
    if missing:
        raise ValueError(f"{len(missing)} annotated recordings are not in recordings.csv, e.g. {sorted(missing)[:3]}")
    L, h = spec.length, spec.step
    d = dur.reindex(a["recording"]).to_numpy()
    n = n_clips(d, spec)
    b = a["begin_time_s"].to_numpy(float)
    e = a["end_time_s"].to_numpy(float)
    # candidate clips, one wider on each side than needed; the overlap test below decides
    lo = np.maximum(np.floor((b - L) / h).astype(np.int64), 0)
    hi = np.minimum(np.ceil(e / h).astype(np.int64), n - 1)
    cnt = np.maximum(hi - lo + 1, 0)
    row = np.repeat(np.arange(len(a)), cnt)
    k = lo[row] + (np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt))
    start = k * h
    ov = np.minimum(e[row], start + L) - np.maximum(b[row], start)
    need = np.minimum(spec.min_overlap, (e[row] - b[row]) / 2)
    ok = (ov > 0) & (ov >= need)
    row, k = row[ok], k[ok]
    present = pd.DataFrame({
        "recording": a["recording"].to_numpy()[row],
        "clip": k,
        "species_code": a["species_code"].to_numpy()[row],
        "kind": a["kind"].to_numpy()[row],
        "group": a["group"].to_numpy()[row] if "group" in a else "",
    }).drop_duplicates(["recording", "clip", "species_code"], ignore_index=True)
    placed = np.zeros(len(a), dtype=bool)
    placed[row] = True
    return present, a[~placed]


def flag_alone(present: pd.DataFrame) -> pd.DataFrame:
    """Add the two "only taxon in the clip" flags used for Figure 4.

    ``only_identified``: no other identified taxon (species or domestic) in the clip; an
    unidentified bird or anuran does not count. This is the definition of the paper's figures.
    ``only_any``: nothing else annotated in the clip at all, unidentified included.
    """
    p = present.copy()
    ident = p["kind"].isin(IDENTIFIED_KINDS)
    keys = [p["recording"], p["clip"]]
    n_ident = ident.groupby(keys).transform("sum")
    n_any = p.groupby(["recording", "clip"])["species_code"].transform("size")
    p["only_identified"] = ident & n_ident.eq(1)
    p["only_any"] = n_any.eq(1)
    return p


def code_info(annotations: pd.DataFrame) -> pd.DataFrame:
    """One row per code: name, kind, group and taxonomy, and annotation, recording counts."""
    a = annotations
    cols = [c for c in ("scientific_name", "kind", "group", "class", "order", "family") if c in a]
    info = a.groupby("species_code")[cols].first()
    info["annotations"] = a.groupby("species_code").size()
    info["recordings"] = a.groupby("species_code")["recording"].nunique()
    if "station" in a:
        info["stations"] = a.groupby("species_code")["station"].nunique()
    return info


def class_order(info: pd.DataFrame) -> list[str]:
    """Label columns ordered as in the paper: identified taxa by group, then unidentified."""
    kind_rank = {"species": 0, "domestic": 1, "unidentified": 2}
    group_rank = {g: i for i, g in enumerate(GROUPS)}
    o = info.assign(_k=info["kind"].map(kind_rank).fillna(9), _g=info["group"].map(group_rank).fillna(9))
    return list(o.sort_values(["_k", "_g", "scientific_name"]).index)


def label_table(grid: pd.DataFrame, present: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Wide table: one row per clip of *grid*, one 0/1 column per code in *columns*."""
    wide = (present.assign(v=np.int8(1))
            .pivot_table(index=["recording", "clip"], columns="species_code", values="v",
                         aggfunc="max", fill_value=0))
    wide = wide.reindex(columns=columns, fill_value=0)
    out = grid.join(wide, on=["recording", "clip"])
    out[columns] = out[columns].fillna(0).astype(np.int8)
    out.insert(out.columns.get_loc(columns[0]) if columns else len(out.columns), "n_labels",
               out[columns].sum(axis=1).astype(np.int16) if columns else 0)
    return out


def class_summary(info: pd.DataFrame, present: pd.DataFrame) -> pd.DataFrame:
    """Per-code counts of clips (Figures 3-4, Supplementary Table 1)."""
    p = flag_alone(present)
    c = p.groupby("species_code").agg(clips=("clip", "size"), clips_only_identified=("only_identified", "sum"),
                                      clips_only_any=("only_any", "sum"))
    s = info.join(c).fillna({"clips": 0, "clips_only_identified": 0, "clips_only_any": 0})
    for col in ("clips", "clips_only_identified", "clips_only_any"):
        s[col] = s[col].astype(np.int64)
    return s.loc[class_order(info)].reset_index()


@dataclass
class ClipResult:
    spec: ClipSpec
    grid: pd.DataFrame  # every clip
    present: pd.DataFrame  # long: recording, clip, species_code, kind, group
    labels: pd.DataFrame  # wide: grid + one column per code
    classes: pd.DataFrame  # per-code summary
    unplaced: pd.DataFrame  # annotations that touch no clip
    dropped_recordings: int  # recordings left out by the exhaustive filter


def build_clips(pkg, spec: ClipSpec = ClipSpec(), kinds=RELEASE_KINDS, groups=GROUPS,
                exhaustive_only: bool = True, positive_only: bool = False) -> ClipResult:
    """The whole clip set of a package, as ``pamtanal-clips`` writes it."""
    rec = pkg.recordings
    dropped = 0
    if exhaustive_only and "exhaustive" in rec:
        dropped = int((~rec["exhaustive"]).sum())
        rec = rec[rec["exhaustive"]]
    ann = select_annotations(pkg.annotations, kinds, groups)
    ann = ann[ann["recording"].isin(rec["recording"])]
    present, unplaced = presence(ann, rec, spec)
    grid = clip_grid(rec, spec)
    info = code_info(ann)
    columns = class_order(info)
    labels = label_table(grid, present, columns)
    if positive_only:
        labels = labels[labels["n_labels"] > 0].reset_index(drop=True)
        grid = labels[grid.columns]
    return ClipResult(spec, grid, present, labels, class_summary(info, present), unplaced, dropped)
