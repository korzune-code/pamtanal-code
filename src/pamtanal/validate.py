"""Integrity and consistency checks run on the released package (Supplementary Table 3).

Each check counts the records it looked at and the records that failed, and keeps a few
examples of each failure. The eleven checks of Supplementary Table 3 come first, in its order;
the checks marked ``extra`` are not in the table but guard claims made elsewhere in the paper.
"""
from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import soundfile as sf

from .clips import ClipSpec, build_clips
from .package import IDENTIFIED_KINDS, RELEASE_KINDS, Package, read_table, stem

STEM_RE = re.compile(r"^(?P<station>[^_]+)_(?P<site>[^_]+)_(?P<date>\d{8})_(?P<time>\d{6})$")
RAVEN_COLS = ["Selection", "Begin Time (s)", "End Time (s)", "Low Freq (Hz)", "High Freq (Hz)"]
#: label codes and kinds that mean human voice or music (removed before release, Methods)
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
    raven_labels: bool = True  # the Raven Label must equal species_code
    audio: bool = True  # decode every audio file (slow)
    checksums: bool = False  # verify checksums.sha256 (slow: reads every file)
    voice_codes: frozenset = VOICE_CODES
    curation_flags: set[str] | None = None  # recordings flagged with voice or music in the curation records
    workers: int | None = None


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
        return {"key": self.key, "check": self.name, "criterion": self.criterion, "unit": self.unit,
                "extra": self.extra, "records_checked": self.checked, "failures": self.failed,
                "status": self.status, "skipped": self.skipped, "note": self.note, "examples": self.examples}


# ------------------------------------------------------------------------------------------ helpers
def _rec_index(pkg: Package) -> pd.DataFrame:
    return pkg.recordings.drop_duplicates("recording").set_index("recording")


def _files(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir() if p.is_file()} if folder.is_dir() else set()


# ------------------------------------------------------------------------------- Supplementary Table 3
def check_pairing(pkg: Package, opt: Options) -> Check:
    c = Check("pairing", "File pairing", "every annotation has its recording; every recording has its "
              "selection table; pairing recoverable from the file stem", "recordings")
    rec = pkg.recordings
    c.checked = len(rec)
    dup = rec[rec["recording"].duplicated(keep=False)]
    for r in sorted(set(dup["recording"])):
        c.fail(r, f"{r}: listed {int((rec['recording'] == r).sum())} times in recordings.csv")
    known = set(rec["recording"])
    for r in sorted(set(pkg.annotations["recording"]) - known):
        c.fail(r, f"{r}: in annotations.csv, not in recordings.csv")
    annotated = set(pkg.annotations["recording"])
    stations = set(rec["station"])
    listed_audio: dict[str, set] = {s: set() for s in stations}
    listed_raven: dict[str, set] = {s: set() for s in stations}
    for st, r, lf in zip(rec["station"], rec["recording"], rec["label_file"]):
        listed_audio[st].add(r)
        listed_raven[st].add(lf)
        if r not in annotated:
            c.fail(r, f"{r}: no annotation (every published recording holds at least one)")
        if not pkg.audio_path(st, r).is_file():
            c.fail(r, f"{r}: audio file missing in stations/{st}/recordings/")
        if not lf:
            c.fail(r, f"{r}: label_file is empty")
            continue
        if not pkg.raven_path(st, lf).is_file():
            c.fail(r, f"{r}: selection table {lf} missing in stations/{st}/annotations/")
        if stem(r) != stem(lf):
            c.fail(r, f"{r}: paired with {lf}, a different stem")
    folders = {p.name for p in (pkg.root / "stations").iterdir() if p.is_dir()} if (pkg.root / "stations").is_dir() else set()
    for st in sorted(folders - stations):
        c.fail(f"folder:{st}", f"stations/{st}/ has no row in recordings.csv")
    for st in sorted(stations):
        for name in sorted(_files(pkg.root / "stations" / st / "recordings") - listed_audio[st]):
            c.fail(f"file:{st}/{name}", f"stations/{st}/recordings/{name} is not in recordings.csv")
        for name in sorted(_files(pkg.root / "stations" / st / "annotations") - listed_raven[st]):
            c.fail(f"file:{st}/{name}", f"stations/{st}/annotations/{name} is not in recordings.csv")
    return c


def _annotation_frame(pkg: Package) -> pd.DataFrame:
    a = pkg.annotations.reset_index(drop=True)
    r = _rec_index(pkg)
    a = a.assign(_dur=a["recording"].map(r["duration_s"]).astype(float),
                 _sr=a["recording"].map(r["sample_rate"]).astype(float))
    a["_id"] = a["recording"] + "#" + a["selection"].astype(str)
    return a


def check_time(pkg: Package, opt: Options) -> Check:
    c = Check("time", "Time bounds", "0 ≤ `begin_time_s` < `end_time_s` ≤ `duration_s`", "annotations")
    a = _annotation_frame(pkg)
    c.checked = len(a)
    b, e, d = a["begin_time_s"], a["end_time_s"], a["_dur"]
    for mask, why in ((b < 0, "begins before 0 s"), (~(b < e), "does not end after it begins"),
                      (e > d + opt.time_tol, "ends after the recording"), (d.isna(), "recording has no duration")):
        for i in np.flatnonzero(mask.to_numpy()):
            c.fail(a.at[i, "_id"], f"{a.at[i, '_id']}: {why} ({b.iat[i]:.6f}–{e.iat[i]:.6f} s, duration {d.iat[i]:.6f} s)")
    c.note = f"tolerance {opt.time_tol:g} s on the end"
    return c


def check_freq(pkg: Package, opt: Options) -> Check:
    c = Check("freq", "Frequency bounds", "0 ≤ `low_freq_hz` < `high_freq_hz` ≤ `sample_rate`/2", "annotations")
    a = _annotation_frame(pkg)
    c.checked = len(a)
    lo, hi, nyq = a["low_freq_hz"], a["high_freq_hz"], a["_sr"] / 2
    for mask, why in ((lo < 0, "low bound below 0 Hz"), (~(lo < hi), "low bound not below high bound"),
                      (hi > nyq, "high bound above Nyquist"), (nyq.isna(), "recording has no sample rate")):
        for i in np.flatnonzero(mask.to_numpy()):
            c.fail(a.at[i, "_id"], f"{a.at[i, '_id']}: {why} ({lo.iat[i]:g}–{hi.iat[i]:g} Hz, Nyquist {nyq.iat[i]:g})")
    return c


def check_degenerate(pkg: Package, opt: Options) -> Check:
    c = Check("degenerate", "Degenerate boxes", "zero duration or zero bandwidth", "annotations")
    a = _annotation_frame(pkg)
    c.checked = len(a)
    mask = (a["end_time_s"] - a["begin_time_s"]).abs().lt(1e-9) | (a["high_freq_hz"] - a["low_freq_hz"]).abs().lt(1e-9)
    for i in np.flatnonzero(mask.to_numpy()):
        c.fail(a.at[i, "_id"], f"{a.at[i, '_id']}: zero duration or zero bandwidth")
    return c


def check_duplicates(pkg: Package, opt: Options) -> Check:
    c = Check("duplicates", "Duplicates", "same recording, same bounds, same code", "annotations")
    a = _annotation_frame(pkg)
    c.checked = len(a)
    keys = ["recording", "begin_time_s", "end_time_s", "low_freq_hz", "high_freq_hz", "species_code"]
    dup = a.duplicated(keys, keep="first")
    for i in np.flatnonzero(dup.to_numpy()):
        c.fail(a.at[i, "_id"], f"{a.at[i, '_id']}: repeats another selection of {a.at[i, 'species_code']}")
    sel = a.duplicated(["recording", "selection"], keep="first")
    for i in np.flatnonzero(sel.to_numpy()):
        c.fail(a.at[i, "_id"], f"{a.at[i, '_id']}: Selection number used twice in the recording")
    return c


def _decode(path: Path):
    """(sample_rate, channels, frames) after reading the whole file, or an error message."""
    try:
        with sf.SoundFile(path) as f:
            n = 0
            for block in f.blocks(blocksize=1 << 18, dtype="int16", always_2d=True):
                n += len(block)
            if n != f.frames:
                return f"decoded {n} frames, header says {f.frames}"
            return f.samplerate, f.channels, n
    except Exception as e:  # noqa: BLE001 - any decoder failure is a finding
        return f"cannot decode: {e}"


def check_audio(pkg: Package, opt: Options, progress=None) -> Check:
    c = Check("audio", "Audio integrity", "decodes in full; sample rate, channels, and duration "
              f"(± {opt.duration_tol:g} s) match `recordings.csv`", "recordings")
    if not opt.audio:
        c.skipped = "audio not decoded (--skip-audio)"
        return c
    rec = pkg.recordings
    paths = [pkg.audio_path(s, r) for s, r in zip(rec["station"], rec["recording"])]
    with ThreadPoolExecutor(max_workers=opt.workers) as ex:
        results = ex.map(lambda p: _decode(p) if p.is_file() else "file missing", paths)
        for n, (row, res) in enumerate(zip(rec.itertuples(index=False), results), 1):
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
            if progress and (n % 200 == 0 or n == len(paths)):
                progress("audio", n, len(paths))
    return c


def _codes(s: pd.Series) -> set[str]:
    return {x for x in s if x}


def check_derived(pkg: Package, opt: Options) -> Check:
    c = Check("derived", "Derived columns", "`n_annotations`, `species_present`, `period_start`, `period_end`, "
              "`n_recordings` recomputed from `annotations.csv`", "rows")
    a, rec, sites = pkg.annotations, pkg.recordings, pkg.sites
    by_rec = a.groupby("recording")
    n_ann = by_rec.size()
    present = {r: set(s) for r, s in by_rec["species_code"]}
    for row in rec.itertuples(index=False):
        c.checked += 1
        r = row.recording
        k = f"recordings:{r}"
        if "n_annotations" in rec and int(row.n_annotations) != int(n_ann.get(r, 0)):
            c.fail(k, f"recordings.csv {r}: n_annotations {row.n_annotations}, recomputed {int(n_ann.get(r, 0))}")
        if "species_present" in rec:
            pub = set(filter(None, str(row.species_present).split("|")))
            if pub != present.get(r, set()):
                diff = sorted(pub ^ present.get(r, set()))[:6]
                c.fail(k, f"recordings.csv {r}: species_present differs from annotations ({', '.join(diff)})")
    ra = rec.merge(a.groupby("recording").size().rename("_n"), left_on="recording", right_index=True, how="left")
    g = ra.groupby(["station", "site"])
    expect = pd.DataFrame({
        "period_start": g["recording_date"].min(), "period_end": g["recording_date"].max(),
        "n_recordings": g.size(), "n_annotations": g["_n"].sum().astype(int),
        "total_duration_h": g["duration_s"].sum() / 3600,
    })
    for row in sites.itertuples(index=False):
        c.checked += 1
        key = (row.station, row.site)
        k = f"sites:{row.station}/{row.site}"
        if key not in expect.index:
            c.fail(k, f"sites.csv {row.station}/{row.site}: no recording at this point")
            continue
        e = expect.loc[key]
        for col in ("period_start", "period_end", "n_recordings", "n_annotations"):
            if col in sites and str(getattr(row, col)) != str(e[col]):
                c.fail(k, f"sites.csv {row.station}/{row.site}: {col} {getattr(row, col)}, recomputed {e[col]}")
        if "total_duration_h" in sites and abs(float(row.total_duration_h) - e["total_duration_h"]) > opt.hours_tol:
            c.fail(k, f"sites.csv {row.station}/{row.site}: total_duration_h {row.total_duration_h}, "
                      f"recomputed {e['total_duration_h']:.4f}")
    points = set(zip(rec["station"], rec["site"])) - set(zip(sites["station"], sites["site"]))
    for st, si in sorted(points):
        c.fail(f"sites:{st}/{si}", f"recordings at {st}/{si}, which has no row in sites.csv")
    if pkg.species is not None:
        _check_species_table(pkg, c)
    return c


def _pick(df: pd.DataFrame, *names):
    return next((n for n in names if n in df.columns), None)


def _check_species_table(pkg: Package, c: Check) -> None:
    sp = pkg.species
    key = _pick(sp, "species_code", "code")
    if key is None:
        c.fail("species:", "species.csv has no species_code column")
        return
    ident = pkg.annotations[pkg.annotations["kind"].isin(IDENTIFIED_KINDS)]
    g = ident.groupby("species_code")
    expect = pd.DataFrame({"annotations": g.size(), "recordings": g["recording"].nunique(),
                           "stations": g["station"].nunique()})
    res = build_clips(pkg, ClipSpec(), kinds=IDENTIFIED_KINDS)
    expect["clips"] = res.classes.set_index("species_code")["clips"]
    cols = {"annotations": _pick(sp, "annotations", "n_annotations"),
            "recordings": _pick(sp, "recordings", "n_recordings"),
            "stations": _pick(sp, "stations", "n_stations"),
            "clips": _pick(sp, "clips", "n_clips", "clips_3s", "3-s clips")}
    for row in sp.to_dict("records"):
        c.checked += 1
        code = row[key]
        k = f"species:{code}"
        if code not in expect.index:
            c.fail(k, f"species.csv {code}: no identified annotation with this code")
            continue
        for what, col in cols.items():
            if col and int(row[col]) != int(expect.at[code, what]):
                c.fail(k, f"species.csv {code}: {col} {row[col]}, recomputed {int(expect.at[code, what])}")
    for code in sorted(set(expect.index) - set(sp[key])):
        c.fail(f"species:{code}", f"species.csv lacks {code}, which has identified annotations")


def _read_raven(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, encoding="utf-8")


def check_raven(pkg: Package, opt: Options) -> Check:
    c = Check("raven", "Raven tables", "same rows and `Selection` numbers as `annotations.csv`", "tables")
    by_rec = {r: g for r, g in pkg.annotations.groupby("recording")}
    labels_differ = 0
    for row in pkg.recordings.itertuples(index=False):
        p = pkg.raven_path(row.station, row.label_file) if row.label_file else None
        if p is None or not p.is_file():
            continue  # reported by File pairing
        c.checked += 1
        k = row.label_file
        try:
            t = _read_raven(p)
        except Exception as e:  # noqa: BLE001
            c.fail(k, f"{k}: cannot read ({e})")
            continue
        miss = [col for col in RAVEN_COLS if col not in t.columns]
        if miss:
            c.fail(k, f"{k}: missing columns {miss}")
            continue
        a = by_rec.get(row.recording, pkg.annotations.iloc[0:0])
        t = t.assign(Selection=pd.to_numeric(t["Selection"], errors="coerce"))
        if t["Selection"].isna().any() or t["Selection"].duplicated().any():
            c.fail(k, f"{k}: Selection numbers missing, not numeric or repeated")
            continue
        ts, as_ = set(t["Selection"].astype(int)), set(a["selection"].astype(int))
        if ts != as_:
            c.fail(k, f"{k}: {len(ts - as_)} selections only in the table, {len(as_ - ts)} only in annotations.csv")
            continue
        m = t.set_index(t["Selection"].astype(int)).join(a.set_index(a["selection"].astype(int)), how="inner")
        for rc, ac, tol in (("Begin Time (s)", "begin_time_s", opt.raven_time_tol),
                            ("End Time (s)", "end_time_s", opt.raven_time_tol),
                            ("Low Freq (Hz)", "low_freq_hz", opt.raven_freq_tol),
                            ("High Freq (Hz)", "high_freq_hz", opt.raven_freq_tol)):
            bad = (pd.to_numeric(m[rc], errors="coerce") - m[ac]).abs().gt(tol) | pd.to_numeric(m[rc], errors="coerce").isna()
            if bad.any():
                c.fail(k, f"{k}: {rc} differs from {ac} in {int(bad.sum())} selections (e.g. {int(bad.idxmax())})")
        if "Begin File" in m and m["Begin File"].ne(row.recording).any():
            c.fail(k, f"{k}: Begin File is not {row.recording}")
        if opt.raven_labels:
            if "Label" not in m:
                c.fail(k, f"{k}: no Label column")
            elif m["Label"].ne(m["species_code"]).any():
                labels_differ += 1
                bad = m[m["Label"].ne(m["species_code"])].iloc[0]
                c.fail(k, f"{k}: Label {bad['Label']!r} is not species_code {bad['species_code']!r} "
                          f"({int(m['Label'].ne(m['species_code']).sum())} selections)")
    c.note = f"times ± {opt.raven_time_tol:g} s, frequencies ± {opt.raven_freq_tol:g} Hz" + (
        f"; {labels_differ} tables with a Label other than species_code" if labels_differ else "")
    return c


def check_dates(pkg: Package, opt: Options) -> Check:
    c = Check("dates", "Dates and times", "`recording_date` and `recording_time` match the file stem", "recordings")
    rec = pkg.recordings
    for row in rec.itertuples(index=False):
        c.checked += 1
        r = row.recording
        m = STEM_RE.match(stem(r))
        if not m:
            c.fail(r, f"{r}: stem is not STATION_SITE_YYYYMMDD_HHMMSS")
            continue
        d, t = m["date"], m["time"]
        want = {"station": m["station"], "site": m["site"],
                "recording_date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "recording_time": f"{t[:2]}:{t[2:4]}:{t[4:]}"}
        for col, v in want.items():
            if str(getattr(row, col)) != v:
                c.fail(r, f"{r}: {col} {getattr(row, col)}, stem says {v}")
    ri = _rec_index(pkg)
    a = pkg.annotations
    for col in ("station", "site", "recording_date", "recording_time"):
        if col not in a:
            continue
        bad = a[a[col].ne(a["recording"].map(ri[col]).fillna(""))]
        for r in sorted(set(bad["recording"]) & set(ri.index)):
            c.fail(r, f"{r}: annotations.csv {col} differs from recordings.csv")
    return c


def check_codes(pkg: Package, opt: Options) -> Check:
    c = Check("codes", "Codes", "`species_code` and `scientific_name` map one to one", "codes")
    a = pkg.annotations
    ident = a[a["kind"].isin(IDENTIFIED_KINDS)]
    c.checked = int(a["species_code"].nunique())
    for code, s in ident.groupby("species_code")["scientific_name"]:
        names = sorted(set(s))
        if len(names) != 1 or not names[0]:
            c.fail(code, f"{code}: names {names}")
    for name, s in ident.groupby("scientific_name")["species_code"]:
        codes = sorted(set(s))
        if len(codes) != 1:
            for code in codes:
                c.fail(code, f"{name!r}: codes {codes}")
    shared = set(ident["species_code"]) & set(a.loc[~a["kind"].isin(IDENTIFIED_KINDS), "species_code"])
    for code in sorted(shared):
        c.fail(code, f"{code}: used both for identified and for other kinds")
    unid = a[a["kind"].eq("unidentified")]
    for code in sorted(set(unid.loc[unid["scientific_name"].ne(""), "species_code"])):
        c.fail(code, f"{code}: unidentified but carries a scientific name")
    if pkg.species is not None and "species_code" in pkg.species and "scientific_name" in pkg.species:
        pub = set(zip(pkg.species["species_code"], pkg.species["scientific_name"]))
        ann = set(zip(ident["species_code"], ident["scientific_name"]))
        for code, name in sorted(pub ^ ann):
            c.fail(code, f"{code} / {name}: pair in only one of species.csv and annotations.csv")
    return c


def check_voice(pkg: Package, opt: Options) -> Check:
    c = Check("voice", "Voice and music", "no published recording labeled with human voice or music "
              "in the curation records", "recordings")
    a = pkg.annotations
    c.checked = len(pkg.recordings)
    bad = a[a["species_code"].str.lower().isin(opt.voice_codes) | a["kind"].isin(VOICE_KINDS)]
    for r, g in bad.groupby("recording"):
        c.fail(r, f"{r}: {len(g)} voice or music annotations ({', '.join(sorted(set(g['species_code'])))})")
    if opt.curation_flags is None:
        c.note = "package labels only; pass --curation-flags to check against the curation records"
    else:
        for r in sorted(set(pkg.recordings["recording"]) & opt.curation_flags):
            c.fail(r, f"{r}: flagged with voice or music in the curation records")
        c.note = f"package labels and {len(opt.curation_flags)} recordings flagged in the curation records"
    return c


# ------------------------------------------------------------------------------------------- extras
def check_schema(pkg: Package, opt: Options) -> Check:
    c = Check("schema", "Schema", "tables have the columns of `datapackage.json`, in order; `kind` in "
              "species/domestic/unidentified; identified taxa carry name, class, order, family", "rows", extra=True)
    tables = {"annotations": pkg.annotations, "recordings": pkg.recordings, "sites": pkg.sites}
    if pkg.species is not None:
        tables["species"] = pkg.species
    for name, df in tables.items():
        fields = pkg.schema_fields(name)
        if fields is None:
            c.fail(f"schema:{name}", f"tables/{name}.csv has no schema in datapackage.json")
        elif list(df.columns) != fields:
            extra, lack = sorted(set(df.columns) - set(fields)), sorted(set(fields) - set(df.columns))
            c.fail(f"schema:{name}", f"tables/{name}.csv columns differ from the schema "
                                     f"(extra {extra}, missing {lack}, or another order)")
    a = pkg.annotations
    c.checked = len(a)
    for kind, n in a.loc[~a["kind"].isin(RELEASE_KINDS), "kind"].value_counts().items():
        c.fail(f"kind:{kind}", f"kind {kind!r} in {n} annotations (not a release kind)")
    ident = a[a["kind"].isin(IDENTIFIED_KINDS)]
    for col in ("scientific_name", "class", "order", "family"):
        if col in ident:
            empty = ident[ident[col].eq("")]
            for code in sorted(set(empty["species_code"])):
                c.fail(f"taxon:{code}", f"{code}: {col} empty ({int((empty['species_code'] == code).sum())} annotations)")
    for col in ("station", "site", "recording", "species_code", "kind"):
        if col in a and a[col].eq("").any():
            c.fail(f"empty:{col}", f"annotations.csv: {int(a[col].eq('').sum())} rows with empty {col}")
    return c


def check_marks(pkg: Package, opt: Options) -> Check:
    c = Check("marks", "Review marks", "`exhaustive` and `reviewed` are true in every recording", "recordings",
              extra=True)
    rec = pkg.recordings
    c.checked = len(rec)
    for col in ("exhaustive", "reviewed"):
        if col not in rec:
            c.fail(f"column:{col}", f"recordings.csv has no {col} column")
            continue
        for r in rec.loc[~rec[col], "recording"]:
            c.fail(r, f"{r}: {col} is false")
    return c


def check_checksums(pkg: Package, opt: Options, progress=None) -> Check:
    c = Check("checksums", "Checksums", "every file matches `checksums.sha256`, and every file is listed",
              "files", extra=True)
    if not opt.checksums:
        c.skipped = "not run (--checksums)"
        return c
    f = pkg.root / "checksums.sha256"
    if not f.is_file():
        c.fail("checksums.sha256", "checksums.sha256 is missing")
        return c
    listed = {}
    for line in f.read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, name = line.split(None, 1)
            listed[name.strip().lstrip("*").replace("\\", "/")] = h.lower()

    def digest(rel):
        p = pkg.root / rel
        if not p.is_file():
            return None
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()

    names = sorted(listed)
    with ThreadPoolExecutor(max_workers=opt.workers) as ex:
        for n, (rel, h) in enumerate(zip(names, ex.map(digest, names)), 1):
            c.checked += 1
            if h is None:
                c.fail(rel, f"{rel}: listed, not found")
            elif h != listed[rel]:
                c.fail(rel, f"{rel}: checksum differs")
            if progress and (n % 500 == 0 or n == len(names)):
                progress("checksums", n, len(names))
    on_disk = {p.relative_to(pkg.root).as_posix() for p in pkg.root.rglob("*") if p.is_file()}
    for rel in sorted(on_disk - set(listed) - {"checksums.sha256"}):
        c.fail(rel, f"{rel}: not listed in checksums.sha256")
    return c


TABLE3 = (check_pairing, check_time, check_freq, check_degenerate, check_duplicates, check_audio,
          check_derived, check_raven, check_dates, check_codes, check_voice)
EXTRAS = (check_schema, check_marks, check_checksums)


def run_checks(pkg: Package, opt: Options = Options(), only=None, progress=None) -> list[Check]:
    out = []
    for fn in TABLE3 + EXTRAS:
        key = fn.__name__.removeprefix("check_")
        if only and key not in only:
            continue
        if progress:
            progress(key, 0, 0)
        try:
            out.append(fn(pkg, opt, progress) if fn in (check_audio, check_checksums) else fn(pkg, opt))
        except Exception as e:  # noqa: BLE001 - a check that cannot run is reported, not fatal
            c = Check(key, key.capitalize(), "could not run", "records")
            c.fail("error", f"{type(e).__name__}: {e}")
            out.append(c)
    return out


def read_flags(path: str | Path) -> set[str]:
    """Recording names flagged with voice or music: a CSV with a ``recording`` column, or one per line."""
    p = Path(path)
    if p.suffix.lower() == ".csv":
        return set(read_table(p)["recording"])
    return {ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()}
