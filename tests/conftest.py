"""A tiny synthetic PAMtanal package with the edge cases the clip rule must handle.

Recordings (sample rate 8 kHz, mono, 16 bit):
    R1  ST01_P01_20210919_193000  59.99 s  rounds to 60.0 s: 20 clips, the last one padded 0.01 s
    R2  ST01_P02_20210920_050000  10.0 s   3 clips; 9-10 s is a trailing piece, not a clip
    R3  ST02_P03_20220101_000000  7.5 s    2 clips

Annotations (clip index after the arrow, default 3-s rule):
    R1  1 den_nan     2.5-3.5    -> 0, 1   crosses a boundary
        2 den_nan     3.0-4.0    -> 1      starts exactly on a boundary
        3 aves_unid   3.2-3.4    -> 1      unidentified bird
        4 lep_ver    10.0-10.5   -> 3
        5 gal_gal    58.0-59.9   -> 19     domestic
    R2  1 lep_ver     9.2-9.8    -> none   in the trailing piece: unplaced
        2 lep_ver     0.0-3.0    -> 0      ends exactly on a boundary
    R3  1 anura_unid  1.0-2.0    -> 0
        2 den_nan     4.0-5.0    -> 1
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import soundfile as sf

SR = 8000
TAXA = {
    "den_nan": ("species", "Dendropsophus nanus", "Amphibia", "Anura", "Hylidae"),
    "lep_ver": ("species", "Leptotila verreauxi", "Aves", "Columbiformes", "Columbidae"),
    "gal_gal": ("domestic", "Gallus gallus", "Aves", "Galliformes", "Phasianidae"),
    "aves_unid": ("unidentified", "", "Aves", "", ""),
    "anura_unid": ("unidentified", "", "Amphibia", "", ""),
}
RECORDINGS = [  # station, site, stem, duration
    ("ST01", "P01", "ST01_P01_20210919_193000", 59.99),
    ("ST01", "P02", "ST01_P02_20210920_050000", 10.0),
    ("ST02", "P03", "ST02_P03_20220101_000000", 7.5),
]
ANNOTATIONS = [  # stem, selection, begin, end, code
    ("ST01_P01_20210919_193000", 1, 2.5, 3.5, "den_nan"),
    ("ST01_P01_20210919_193000", 2, 3.0, 4.0, "den_nan"),
    ("ST01_P01_20210919_193000", 3, 3.2, 3.4, "aves_unid"),
    ("ST01_P01_20210919_193000", 4, 10.0, 10.5, "lep_ver"),
    ("ST01_P01_20210919_193000", 5, 58.0, 59.9, "gal_gal"),
    ("ST01_P02_20210920_050000", 1, 9.2, 9.8, "lep_ver"),
    ("ST01_P02_20210920_050000", 2, 0.0, 3.0, "lep_ver"),
    ("ST02_P03_20220101_000000", 1, 1.0, 2.0, "anura_unid"),
    ("ST02_P03_20220101_000000", 2, 4.0, 5.0, "den_nan"),
]
ANN_COLS = [
    "station",
    "site",
    "recording",
    "recording_date",
    "recording_time",
    "selection",
    "begin_time_s",
    "end_time_s",
    "low_freq_hz",
    "high_freq_hz",
    "species_code",
    "kind",
    "scientific_name",
    "class",
    "order",
    "family",
]
REC_COLS = [
    "station",
    "site",
    "recording",
    "label_file",
    "recording_date",
    "recording_time",
    "duration_s",
    "sample_rate",
    "channels",
    "bit_depth",
    "n_annotations",
    "species_present",
    "exhaustive",
    "reviewed",
]
SITE_COLS = [
    "station",
    "site",
    "biome",
    "subregion",
    "state",
    "recorder",
    "sample_rate",
    "channels",
    "period_start",
    "period_end",
    "n_recordings",
    "n_annotations",
    "total_duration_h",
]
SPECIES_COLS = [
    "group",
    "class",
    "order",
    "family",
    "scientific_name",
    "species_code",
    "status",
    "checklist",
    "annotations",
    "recordings",
    "clips",
    "stations",
]


def _date(stem):
    d, t = stem.split("_")[2:4]
    return f"{d[:4]}-{d[4:6]}-{d[6:]}", f"{t[:2]}:{t[2:4]}:{t[4:]}"


def _schema(df):
    return {"fields": [{"name": c, "type": "string"} for c in df.columns]}


def build_package(root: Path) -> Path:
    rng = np.random.default_rng(0)
    ann_rows = []
    for stem, sel, b, e, code in ANNOTATIONS:
        st, si = stem.split("_")[:2]
        date, time = _date(stem)
        kind, name, cls, order, fam = TAXA[code]
        ann_rows.append(
            [st, si, f"{stem}.flac", date, time, sel, b, e, 500.0, 3000.0, code, kind, name, cls, order, fam]
        )
    ann = pd.DataFrame(ann_rows, columns=ANN_COLS)
    rec_rows = []
    for st, si, stem, dur in RECORDINGS:
        a = ann[ann.recording == f"{stem}.flac"]
        date, time = _date(stem)
        rec_rows.append(
            [
                st,
                si,
                f"{stem}.flac",
                f"{stem}.Table.1.selections.txt",
                date,
                time,
                dur,
                SR,
                1,
                16,
                len(a),
                "|".join(sorted(set(a.species_code))),
                "true",
                "true",
            ]
        )
        d = root / "stations" / st
        (d / "recordings").mkdir(parents=True, exist_ok=True)
        (d / "annotations").mkdir(parents=True, exist_ok=True)
        x = (rng.standard_normal(int(round(dur * SR))) * 1000).astype(np.int16)
        sf.write(d / "recordings" / f"{stem}.flac", x, SR, subtype="PCM_16")
        raven = pd.DataFrame(
            {
                "Selection": a.selection,
                "View": "Spectrogram 1",
                "Channel": 1,
                "Begin Time (s)": a.begin_time_s.map("{:.6f}".format),
                "End Time (s)": a.end_time_s.map("{:.6f}".format),
                "Low Freq (Hz)": a.low_freq_hz.map("{:.1f}".format),
                "High Freq (Hz)": a.high_freq_hz.map("{:.1f}".format),
                "Begin File": f"{stem}.flac",
                "Label": a.species_code,
            }
        )
        raven.to_csv(d / "annotations" / f"{stem}.Table.1.selections.txt", sep="\t", index=False, lineterminator="\n")
        (d / "metadata.json").write_text("{}", encoding="utf-8")
    rec = pd.DataFrame(rec_rows, columns=REC_COLS)
    sites = []
    for (st, si), g in rec.groupby(["station", "site"]):
        sites.append(
            [
                st,
                si,
                "Pantanal",
                "Abobral",
                "MS",
                "AudioMoth",
                SR,
                1,
                g.recording_date.min(),
                g.recording_date.max(),
                len(g),
                int(g.n_annotations.sum()),
                round(g.duration_s.sum() / 3600, 2),
            ]
        )
    sites = pd.DataFrame(sites, columns=SITE_COLS)
    ident = ann[ann.kind.isin(["species", "domestic"])]
    clips = {"den_nan": 3, "lep_ver": 2, "gal_gal": 1}  # by hand, from the table in the docstring
    sp = []
    for code, g in ident.groupby("species_code"):
        kind, name, cls, order, fam = TAXA[code]
        sp.append(
            [
                "domestic" if kind == "domestic" else {"Aves": "birds", "Amphibia": "anurans"}[cls],
                cls,
                order,
                fam,
                name,
                code,
                "domestic" if kind == "domestic" else "wild",
                "x",
                len(g),
                g.recording.nunique(),
                clips[code],
                g.station.nunique(),
            ]
        )
    sp = pd.DataFrame(sp, columns=SPECIES_COLS)
    t = root / "tables"
    t.mkdir(parents=True, exist_ok=True)
    tables = {"annotations": ann, "recordings": rec, "sites": sites, "species": sp}
    for name, df in tables.items():
        df.to_csv(t / f"{name}.csv", index=False, lineterminator="\n")
    dp = {
        "name": "pamtanal-test",
        "version": "0.0.1",
        "resources": [{"name": n, "path": f"tables/{n}.csv", "schema": _schema(df)} for n, df in tables.items()],
    }
    (root / "datapackage.json").write_text(json.dumps(dp, indent=2), encoding="utf-8")
    write_checksums(root)
    return root


def write_checksums(root: Path) -> None:
    lines = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "checksums.sha256":
            lines.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(root).as_posix()}")
    (root / "checksums.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def package_dir(tmp_path) -> Path:
    return build_package(tmp_path / "pkg")


def edit_table(root: Path, name: str, fn) -> None:
    """Rewrite tables/<name>.csv through *fn* (a DataFrame -> DataFrame), all columns as text."""
    p = root / "tables" / f"{name}.csv"
    df = pd.read_csv(p, dtype=str, keep_default_na=False)
    fn(df).to_csv(p, index=False, lineterminator="\n")
