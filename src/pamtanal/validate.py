"""Integrity and consistency checks run on the released package (Supplementary Table 3).

Each check counts the records it looked at and the records that failed, and keeps a few
examples of each failure. The eleven checks of Supplementary Table 3 come first, in its order;
the checks marked ``extra`` are not in the table but guard claims made elsewhere in the paper.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import soundfile as sf

from .clips import ClipSpec, build_clips
from .package import IDENTIFIED_KINDS, RELEASE_KINDS, Package, read_table, sha256_file, stem

# An optional _N suffix tells apart a second recording that starts in the same
# second at the same point (six in the 2026 release).
STEM_RE = re.compile(r"^(?P<station>[^_]+)_(?P<site>[^_]+)_(?P<date>\d{8})_(?P<time>\d{6})(?:_\d+)?$")
RAVEN_COLUMNS = ["Selection", "Begin Time (s)", "End Time (s)", "Low Freq (Hz)", "High Freq (Hz)"]
RAVEN_BOUNDS = [
    ("Begin Time (s)", "begin_time_s", "raven_time_tol"),
    ("End Time (s)", "end_time_s", "raven_time_tol"),
    ("Low Freq (Hz)", "low_freq_hz", "raven_freq_tol"),
    ("High Freq (Hz)", "high_freq_hz", "raven_freq_tol"),
]
VOICE_CODES = frozenset({"human", "anthro", "voice", "voz", "music", "musica", "speech", "hom_sap"})
VOICE_KINDS = frozenset({"anthropophony"})
MAX_EXAMPLES = 20


@dataclass
class Options:
    time_tol: float = 1e-6  # s, slack on end_time_s <= duration_s
    duration_tol: float = 1e-3  # s, decoded audio against duration_s
    raven_time_tol: float = 1e-5  # s, Raven writes 6 decimals
    raven_freq_tol: float = 0.05  # Hz, Raven writes 1 decimal
    hours_tol: float = 0.006  # h, total_duration_h is published with 2 decimals
    raven_labels: bool = True
    audio: bool = True
    checksums: bool = False
    voice_codes: frozenset = VOICE_CODES
    curation_flags: set[str] | None = None
    workers: int | None = None
    progress: Callable[[str, int, int], None] | None = None


@dataclass
class Check:
    key: str
    name: str
    criterion: str
    unit: str
    extra: bool = False
    checked: int = 0
    failed_keys: set = field(default_factory=set)
    examples: list[str] = field(default_factory=list)
    skipped: str | None = None
    note: str = ""

    def fail(self, key, message: str) -> None:
        self.failed_keys.add(key)
        if len(self.examples) < MAX_EXAMPLES:
            self.examples.append(message)

    @property
    def failed(self) -> int:
        return len(self.failed_keys)

    @property
    def status(self) -> str:
        if self.skipped:
            return "skipped"
        return "pass" if self.failed == 0 else "FAIL"

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "check": self.name,
            "criterion": self.criterion,
            "unit": self.unit,
            "extra": self.extra,
            "records_checked": self.checked,
            "failures": self.failed,
            "status": self.status,
            "skipped": self.skipped,
            "note": self.note,
            "examples": self.examples,
        }


def _recordings_by_name(pkg: Package) -> pd.DataFrame:
    return pkg.recordings.drop_duplicates("recording").set_index("recording")


def _files(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir() if p.is_file()} if folder.is_dir() else set()


def _annotations_with_recording(pkg: Package) -> pd.DataFrame:
    """Annotations with the duration and sample rate of their recording, and an ``_id`` for messages."""
    a = pkg.annotations.reset_index(drop=True)
    r = _recordings_by_name(pkg)
    a["_dur"] = a["recording"].map(r["duration_s"]).astype(float)
    a["_sr"] = a["recording"].map(r["sample_rate"]).astype(float)
    a["_id"] = a["recording"] + "#" + a["selection"].astype(str)
    return a


def _fail_rows(c: Check, a: pd.DataFrame, mask: pd.Series, describe: Callable[[int], str]) -> None:
    for i in np.flatnonzero(mask.to_numpy()):
        c.fail(a.at[i, "_id"], f"{a.at[i, '_id']}: {describe(i)}")


def check_pairing(pkg: Package, opt: Options) -> Check:
    c = Check(
        "pairing",
        "File pairing",
        "every annotation has its recording; every recording has its selection table; "
        "pairing recoverable from the file stem",
        "recordings",
    )
    rec = pkg.recordings
    c.checked = len(rec)
    for r, n in rec["recording"].value_counts().items():
        if n > 1:
            c.fail(r, f"{r}: listed {n} times in recordings.csv")
    annotated = set(pkg.annotations["recording"])
    for r in sorted(annotated - set(rec["recording"])):
        c.fail(r, f"{r}: in annotations.csv, not in recordings.csv")

    stations = set(rec["station"])
    listed_audio = {s: set() for s in stations}
    listed_raven = {s: set() for s in stations}
    for st, r, lf in zip(rec["station"], rec["recording"], rec["label_file"]):
        listed_audio[st].add(r)
        listed_raven[st].add(lf)
        if not pkg.audio_path(st, r).is_file():
            c.fail(r, f"{r}: audio file missing in stations/{st}/recordings/")
        if not lf:
            c.fail(r, f"{r}: label_file is empty")
            continue
        if not pkg.raven_path(st, lf).is_file():
            c.fail(r, f"{r}: selection table {lf} missing in stations/{st}/annotations/")
        if stem(r) != stem(lf):
            c.fail(r, f"{r}: paired with {lf}, a different stem")

    stations_dir = pkg.root / "stations"
    folders = {p.name for p in stations_dir.iterdir() if p.is_dir()} if stations_dir.is_dir() else set()
    for st in sorted(folders - stations):
        c.fail(f"folder:{st}", f"stations/{st}/ has no row in recordings.csv")
    for st in sorted(stations):
        for sub, listed in (("recordings", listed_audio[st]), ("annotations", listed_raven[st])):
            for name in sorted(_files(stations_dir / st / sub) - listed):
                c.fail(f"file:{st}/{name}", f"stations/{st}/{sub}/{name} is not in recordings.csv")
    return c


def check_time(pkg: Package, opt: Options) -> Check:
    c = Check("time", "Time bounds", "0 ≤ `begin_time_s` < `end_time_s` ≤ `duration_s`", "annotations")
    a = _annotations_with_recording(pkg)
    c.checked = len(a)
    b, e, d = a["begin_time_s"], a["end_time_s"], a["_dur"]
    for mask, why in (
        (b < 0, "begins before 0 s"),
        (~(b < e), "does not end after it begins"),
        (e > d + opt.time_tol, "ends after the recording"),
        (d.isna(), "recording has no duration"),
    ):
        _fail_rows(c, a, mask, lambda i, why=why: f"{why} ({b[i]:.6f}–{e[i]:.6f} s, duration {d[i]:.6f} s)")
    c.note = f"tolerance {opt.time_tol:g} s on the end"
    return c


def check_freq(pkg: Package, opt: Options) -> Check:
    c = Check("freq", "Frequency bounds", "0 ≤ `low_freq_hz` < `high_freq_hz` ≤ `sample_rate`/2", "annotations")
    a = _annotations_with_recording(pkg)
    c.checked = len(a)
    lo, hi, nyq = a["low_freq_hz"], a["high_freq_hz"], a["_sr"] / 2
    for mask, why in (
        (lo < 0, "low bound below 0 Hz"),
        (~(lo < hi), "low bound not below high bound"),
        (hi > nyq, "high bound above Nyquist"),
        (nyq.isna(), "recording has no sample rate"),
    ):
        _fail_rows(c, a, mask, lambda i, why=why: f"{why} ({lo[i]:g}–{hi[i]:g} Hz, Nyquist {nyq[i]:g})")
    return c


def check_degenerate(pkg: Package, opt: Options) -> Check:
    c = Check("degenerate", "Degenerate boxes", "zero duration or zero bandwidth", "annotations")
    a = _annotations_with_recording(pkg)
    c.checked = len(a)
    zero_time = (a["end_time_s"] - a["begin_time_s"]).abs() < 1e-9
    zero_band = (a["high_freq_hz"] - a["low_freq_hz"]).abs() < 1e-9
    _fail_rows(c, a, zero_time | zero_band, lambda i: "zero duration or zero bandwidth")
    return c


def check_duplicates(pkg: Package, opt: Options) -> Check:
    c = Check("duplicates", "Duplicates", "same recording, same bounds, same code", "annotations")
    a = _annotations_with_recording(pkg)
    c.checked = len(a)
    same_box = a.duplicated(["recording", "begin_time_s", "end_time_s", "low_freq_hz", "high_freq_hz", "species_code"])
    _fail_rows(c, a, same_box, lambda i: f"repeats another selection of {a.at[i, 'species_code']}")
    same_number = a.duplicated(["recording", "selection"])
    _fail_rows(c, a, same_number, lambda i: "Selection number used twice in the recording")
    return c


def _decode(path: Path):
    """(sample_rate, channels, frames) after reading the whole file, or an error message."""
    if not path.is_file():
        return "file missing"
    try:
        with sf.SoundFile(path) as f:
            n = sum(len(block) for block in f.blocks(blocksize=1 << 18, dtype="int16", always_2d=True))
            if n != f.frames:
                return f"decoded {n} frames, header says {f.frames}"
            return f.samplerate, f.channels, n
    except Exception as e:  # any decoder failure is a finding, not a crash
        return f"cannot decode: {e}"


def check_audio(pkg: Package, opt: Options) -> Check:
    c = Check(
        "audio",
        "Audio integrity",
        f"decodes in full; sample rate, channels, and duration (± {opt.duration_tol:g} s) match `recordings.csv`",
        "recordings",
    )
    if not opt.audio:
        c.skipped = "audio not decoded (--skip-audio)"
        return c
    rec = pkg.recordings
    paths = [pkg.audio_path(s, r) for s, r in zip(rec["station"], rec["recording"])]
    with ThreadPoolExecutor(max_workers=opt.workers) as ex:
        for n, (row, res) in enumerate(zip(rec.itertuples(index=False), ex.map(_decode, paths)), 1):
            c.checked += 1
            r = row.recording
            if isinstance(res, str):
                c.fail(r, f"{r}: {res}")
            else:
                sr, ch, frames = res
                if sr != int(row.sample_rate):
                    c.fail(r, f"{r}: sample rate {sr}, table says {row.sample_rate}")
                if ch != int(row.channels):
                    c.fail(r, f"{r}: {ch} channels, table says {row.channels}")
                if abs(frames / sr - float(row.duration_s)) > opt.duration_tol:
                    c.fail(r, f"{r}: lasts {frames / sr:.6f} s, table says {float(row.duration_s):.6f} s")
            if opt.progress and (n % 200 == 0 or n == len(paths)):
                opt.progress("audio", n, len(paths))
    return c


def check_derived(pkg: Package, opt: Options) -> Check:
    c = Check(
        "derived",
        "Derived columns",
        "`n_annotations`, `species_present`, `period_start`, `period_end`, `n_recordings` "
        "recomputed from `annotations.csv`",
        "rows",
    )
    a, rec, sites = pkg.annotations, pkg.recordings, pkg.sites
    n_ann = a.groupby("recording").size()
    present = {r: set(s) for r, s in a.groupby("recording")["species_code"]}
    for row in rec.itertuples(index=False):
        c.checked += 1
        r, k = row.recording, f"recordings:{row.recording}"
        n = int(n_ann.get(r, 0))
        if "n_annotations" in rec and int(row.n_annotations) != n:
            c.fail(k, f"recordings.csv {r}: n_annotations {row.n_annotations}, recomputed {n}")
        if "species_present" in rec:
            published = set(filter(None, str(row.species_present).split("|")))
            diff = sorted(published ^ present.get(r, set()))
            if diff:
                c.fail(k, f"recordings.csv {r}: species_present differs from annotations ({', '.join(diff[:6])})")

    per_point = rec.assign(_n=rec["recording"].map(n_ann).fillna(0)).groupby(["station", "site"])
    expect = pd.DataFrame(
        {
            "period_start": per_point["recording_date"].min(),
            "period_end": per_point["recording_date"].max(),
            "n_recordings": per_point.size(),
            "n_annotations": per_point["_n"].sum().astype(int),
            "total_duration_h": per_point["duration_s"].sum() / 3600,
        }
    )
    for row in sites.itertuples(index=False):
        c.checked += 1
        point, k = f"{row.station}/{row.site}", f"sites:{row.station}/{row.site}"
        if (row.station, row.site) not in expect.index:
            c.fail(k, f"sites.csv {point}: no recording at this point")
            continue
        e = expect.loc[(row.station, row.site)]
        for col in ("period_start", "period_end", "n_recordings", "n_annotations"):
            if col in sites and str(getattr(row, col)) != str(e[col]):
                c.fail(k, f"sites.csv {point}: {col} {getattr(row, col)}, recomputed {e[col]}")
        if "total_duration_h" in sites and abs(float(row.total_duration_h) - e["total_duration_h"]) > opt.hours_tol:
            c.fail(
                k, f"sites.csv {point}: total_duration_h {row.total_duration_h}, recomputed {e['total_duration_h']:.4f}"
            )
    for st, si in sorted(set(zip(rec["station"], rec["site"])) - set(zip(sites["station"], sites["site"]))):
        c.fail(f"sites:{st}/{si}", f"recordings at {st}/{si}, which has no row in sites.csv")

    if pkg.species is not None:
        _check_species_table(pkg, c)
    return c


def _first_column(df: pd.DataFrame, *names: str) -> str | None:
    return next((n for n in names if n in df.columns), None)


def _check_species_table(pkg: Package, c: Check) -> None:
    """Counts in species.csv, clips included, against annotations.csv (part of Derived columns)."""
    sp = pkg.species
    key = _first_column(sp, "species_code", "code")
    if key is None:
        c.fail("species:", "species.csv has no species_code column")
        return
    ident = pkg.annotations[pkg.annotations["kind"].isin(IDENTIFIED_KINDS)].groupby("species_code")
    expect = pd.DataFrame(
        {
            "annotations": ident.size(),
            "recordings": ident["recording"].nunique(),
            "stations": ident["station"].nunique(),
        }
    )
    clips = build_clips(pkg, ClipSpec(), kinds=IDENTIFIED_KINDS).classes.set_index("species_code")["clips"]
    expect["clips"] = clips
    columns = {
        "annotations": _first_column(sp, "annotations", "n_annotations"),
        "recordings": _first_column(sp, "recordings", "n_recordings"),
        "stations": _first_column(sp, "stations", "n_stations"),
        "clips": _first_column(sp, "clips", "n_clips", "n_clips_3s", "clips_3s", "3-s clips"),
    }
    for row in sp.to_dict("records"):
        c.checked += 1
        code = row[key]
        if code not in expect.index:
            c.fail(f"species:{code}", f"species.csv {code}: no identified annotation with this code")
            continue
        for what, col in columns.items():
            if col and int(row[col]) != int(expect.at[code, what]):
                c.fail(
                    f"species:{code}", f"species.csv {code}: {col} {row[col]}, recomputed {int(expect.at[code, what])}"
                )
    for code in sorted(set(expect.index) - set(sp[key])):
        c.fail(f"species:{code}", f"species.csv lacks {code}, which has identified annotations")


def _compare_raven(c: Check, k: str, t: pd.DataFrame, a: pd.DataFrame, recording: str, opt: Options) -> bool:
    """Compare one Raven table with its rows of annotations.csv; True when its Label differs."""
    selection = pd.to_numeric(t["Selection"], errors="coerce")
    if selection.isna().any() or selection.duplicated().any():
        c.fail(k, f"{k}: Selection numbers missing, not numeric or repeated")
        return False
    in_table, in_csv = set(selection.astype(int)), set(a["selection"].astype(int))
    if in_table != in_csv:
        c.fail(
            k,
            f"{k}: {len(in_table - in_csv)} selections only in the table, "
            f"{len(in_csv - in_table)} only in annotations.csv",
        )
        return False
    m = t.set_index(selection.astype(int)).join(a.set_index(a["selection"].astype(int)), how="inner")
    for raven_col, csv_col, tol in RAVEN_BOUNDS:
        v = pd.to_numeric(m[raven_col], errors="coerce")
        bad = v.isna() | (v - m[csv_col]).abs().gt(getattr(opt, tol))
        if bad.any():
            c.fail(
                k, f"{k}: {raven_col} differs from {csv_col} in {int(bad.sum())} selections (e.g. {int(bad.idxmax())})"
            )
    if "Begin File" in m and m["Begin File"].ne(recording).any():
        c.fail(k, f"{k}: Begin File is not {recording}")
    if not opt.raven_labels:
        return False
    if "Label" not in m:
        c.fail(k, f"{k}: no Label column")
        return False
    differ = m["Label"].ne(m["species_code"])
    if differ.any():
        first = m[differ].iloc[0]
        c.fail(
            k,
            f"{k}: Label {first['Label']!r} is not species_code {first['species_code']!r} "
            f"({int(differ.sum())} selections)",
        )
    return bool(differ.any())


def check_raven(pkg: Package, opt: Options) -> Check:
    c = Check("raven", "Raven tables", "same rows and `Selection` numbers as `annotations.csv`", "tables")
    by_recording = dict(tuple(pkg.annotations.groupby("recording")))
    no_rows = pkg.annotations.iloc[0:0]
    labels_differ = 0
    for row in pkg.recordings.itertuples(index=False):
        if not row.label_file or not pkg.raven_path(row.station, row.label_file).is_file():
            continue  # reported by File pairing
        c.checked += 1
        k = row.label_file
        try:
            t = pd.read_csv(pkg.raven_path(row.station, k), sep="\t", dtype=str, keep_default_na=False)
        except Exception as e:  # an unreadable table is a finding, not a crash
            c.fail(k, f"{k}: cannot read ({e})")
            continue
        missing = [col for col in RAVEN_COLUMNS if col not in t.columns]
        if missing:
            c.fail(k, f"{k}: missing columns {missing}")
            continue
        labels_differ += _compare_raven(c, k, t, by_recording.get(row.recording, no_rows), row.recording, opt)
    c.note = f"times ± {opt.raven_time_tol:g} s, frequencies ± {opt.raven_freq_tol:g} Hz"
    if labels_differ:
        c.note += f"; {labels_differ} tables with a Label other than species_code"
    return c


def check_dates(pkg: Package, opt: Options) -> Check:
    c = Check("dates", "Dates and times", "`recording_date` and `recording_time` match the file stem", "recordings")
    for row in pkg.recordings.itertuples(index=False):
        c.checked += 1
        r = row.recording
        m = STEM_RE.match(stem(r))
        if not m:
            c.fail(r, f"{r}: stem is not STATION_SITE_YYYYMMDD_HHMMSS[_N]")
            continue
        d, t = m["date"], m["time"]
        expected = {
            "station": m["station"],
            "site": m["site"],
            "recording_date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
            "recording_time": f"{t[:2]}:{t[2:4]}:{t[4:]}",
        }
        for col, v in expected.items():
            if str(getattr(row, col)) != v:
                c.fail(r, f"{r}: {col} {getattr(row, col)}, stem says {v}")
    rec = _recordings_by_name(pkg)
    a = pkg.annotations
    for col in ("station", "site", "recording_date", "recording_time"):
        if col in a:
            differs = a[a[col].ne(a["recording"].map(rec[col]).fillna(""))]
            for r in sorted(set(differs["recording"]) & set(rec.index)):
                c.fail(r, f"{r}: annotations.csv {col} differs from recordings.csv")
    return c


def check_codes(pkg: Package, opt: Options) -> Check:
    c = Check("codes", "Codes", "`species_code` and `scientific_name` map one to one", "codes")
    a = pkg.annotations
    is_ident = a["kind"].isin(IDENTIFIED_KINDS)
    ident = a[is_ident]
    c.checked = int(a["species_code"].nunique())
    for code, s in ident.groupby("species_code")["scientific_name"]:
        names = sorted(set(s))
        if len(names) != 1 or not names[0]:
            c.fail(code, f"{code}: names {names}")
    for name, s in ident.groupby("scientific_name")["species_code"]:
        codes = sorted(set(s))
        if len(codes) > 1:
            for code in codes:
                c.fail(code, f"{name!r}: codes {codes}")
    for code in sorted(set(ident["species_code"]) & set(a.loc[~is_ident, "species_code"])):
        c.fail(code, f"{code}: used both for identified and for other kinds")
    unid = a[a["kind"].eq("unidentified")]
    for code in sorted(set(unid.loc[unid["scientific_name"].ne(""), "species_code"])):
        c.fail(code, f"{code}: unidentified but carries a scientific name")
    sp = pkg.species
    if sp is not None and {"species_code", "scientific_name"} <= set(sp.columns):
        published = set(zip(sp["species_code"], sp["scientific_name"]))
        annotated = set(zip(ident["species_code"], ident["scientific_name"]))
        for code, name in sorted(published ^ annotated):
            c.fail(code, f"{code} / {name}: pair in only one of species.csv and annotations.csv")
    return c


def check_voice(pkg: Package, opt: Options) -> Check:
    c = Check(
        "voice",
        "Voice and music",
        "no published recording labeled with human voice or music in the curation records",
        "recordings",
    )
    a = pkg.annotations
    c.checked = len(pkg.recordings)
    voice = a[a["species_code"].str.lower().isin(opt.voice_codes) | a["kind"].isin(VOICE_KINDS)]
    for r, g in voice.groupby("recording"):
        c.fail(r, f"{r}: {len(g)} voice or music annotations ({', '.join(sorted(set(g['species_code'])))})")
    if opt.curation_flags is None:
        c.note = "package labels only; pass --curation-flags to check against the curation records"
    else:
        for r in sorted(set(pkg.recordings["recording"]) & opt.curation_flags):
            c.fail(r, f"{r}: flagged with voice or music in the curation records")
        c.note = f"package labels and {len(opt.curation_flags)} recordings flagged in the curation records"
    return c


def check_schema(pkg: Package, opt: Options) -> Check:
    c = Check(
        "schema",
        "Schema",
        "tables have the columns of `datapackage.json`, in order; `kind` in species/domestic/unidentified; "
        "identified taxa carry name, class, order, family",
        "rows",
        extra=True,
    )
    tables = {"annotations": pkg.annotations, "recordings": pkg.recordings, "sites": pkg.sites}
    if pkg.species is not None:
        tables["species"] = pkg.species
    for name, df in tables.items():
        fields = pkg.schema_fields(name)
        if fields is None:
            c.fail(f"schema:{name}", f"tables/{name}.csv has no schema in datapackage.json")
        elif list(df.columns) != fields:
            extra, missing = sorted(set(df.columns) - set(fields)), sorted(set(fields) - set(df.columns))
            c.fail(
                f"schema:{name}",
                f"tables/{name}.csv columns differ from the schema "
                f"(extra {extra}, missing {missing}, or another order)",
            )
    a = pkg.annotations
    c.checked = len(a)
    for kind, n in a.loc[~a["kind"].isin(RELEASE_KINDS), "kind"].value_counts().items():
        c.fail(f"kind:{kind}", f"kind {kind!r} in {n} annotations (not a release kind)")
    ident = a[a["kind"].isin(IDENTIFIED_KINDS)]
    for col in ("scientific_name", "class", "order", "family"):
        if col in ident:
            for code, n in ident.loc[ident[col].eq(""), "species_code"].value_counts().sort_index().items():
                c.fail(f"taxon:{code}", f"{code}: {col} empty ({n} annotations)")
    for col in ("station", "site", "recording", "species_code", "kind"):
        if col in a and a[col].eq("").any():
            c.fail(f"empty:{col}", f"annotations.csv: {int(a[col].eq('').sum())} rows with empty {col}")
    return c


def check_marks(pkg: Package, opt: Options) -> Check:
    c = Check(
        "marks", "Review marks", "`exhaustive` and `reviewed` are true in every recording", "recordings", extra=True
    )
    rec = pkg.recordings
    c.checked = len(rec)
    for col in ("exhaustive", "reviewed"):
        if col not in rec:
            c.fail(f"column:{col}", f"recordings.csv has no {col} column")
            continue
        for r in rec.loc[~rec[col], "recording"]:
            c.fail(r, f"{r}: {col} is false")
    return c


def _digest(path: Path) -> str | None:
    return sha256_file(path) if path.is_file() else None


def check_checksums(pkg: Package, opt: Options) -> Check:
    c = Check(
        "checksums",
        "Checksums",
        "every file matches `checksums.sha256`, and every file is listed",
        "files",
        extra=True,
    )
    if not opt.checksums:
        c.skipped = "not run (--checksums)"
        return c
    sums = pkg.root / "checksums.sha256"
    if not sums.is_file():
        c.fail("checksums.sha256", "checksums.sha256 is missing")
        return c
    listed = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            listed[name.strip().lstrip("*").replace("\\", "/")] = digest.lower()
    names = sorted(listed)
    with ThreadPoolExecutor(max_workers=opt.workers) as ex:
        for n, (rel, digest) in enumerate(zip(names, ex.map(lambda rel: _digest(pkg.root / rel), names)), 1):
            c.checked += 1
            if digest is None:
                c.fail(rel, f"{rel}: listed, not found")
            elif digest != listed[rel]:
                c.fail(rel, f"{rel}: checksum differs")
            if opt.progress and (n % 500 == 0 or n == len(names)):
                opt.progress("checksums", n, len(names))
    on_disk = {p.relative_to(pkg.root).as_posix() for p in pkg.root.rglob("*") if p.is_file()}
    for rel in sorted(on_disk - set(listed) - {"checksums.sha256"}):
        c.fail(rel, f"{rel}: not listed in checksums.sha256")
    return c


TABLE3 = (
    check_pairing,
    check_time,
    check_freq,
    check_degenerate,
    check_duplicates,
    check_audio,
    check_derived,
    check_raven,
    check_dates,
    check_codes,
    check_voice,
)
EXTRAS = (check_schema, check_marks, check_checksums)
KEYS = [fn.__name__.removeprefix("check_") for fn in TABLE3 + EXTRAS]


def run_checks(
    pkg: Package, opt: Options | None = None, only=None, on_check: Callable[[str], None] | None = None
) -> list[Check]:
    """Run the checks (all, or those named in *only*); a check that cannot run is reported as failed."""
    opt = opt or Options()
    results = []
    for key, fn in zip(KEYS, TABLE3 + EXTRAS):
        if only and key not in only:
            continue
        if on_check:
            on_check(key)
        try:
            results.append(fn(pkg, opt))
        except Exception as e:
            c = Check(key, key.capitalize(), "could not run", "records")
            c.fail("error", f"{type(e).__name__}: {e}")
            results.append(c)
    return results


def read_flags(path: str | Path) -> set[str]:
    """Recording names flagged with voice or music: a CSV with a ``recording`` column, or one per line."""
    p = Path(path)
    if p.suffix.lower() == ".csv":
        return set(read_table(p)["recording"])
    return {line.strip() for line in p.read_text(encoding="utf-8").splitlines() if line.strip()}
