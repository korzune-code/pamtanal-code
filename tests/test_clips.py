import math

import numpy as np
import pandas as pd
import pytest

from pamtanal.clips import ClipSpec, build_clips, n_clips, presence, select_annotations
from pamtanal.package import load_package


def reference_clip_table(rec, ann, win=3.0, min_overlap=0.0):
    """The rule as first written for the paper's figures (fig3_species.clip_table, 2026-12-04)."""
    dur = rec.set_index("recording").duration_s.round(1)
    rows = []
    for r, g in ann.groupby("recording"):
        nwin = int(math.floor(dur[r] / win + 1e-9))
        for name, b, e in zip(g.species_code, g.begin_time_s, g.end_time_s):
            need = min(min_overlap, (e - b) / 2)
            k0 = max(0, int(math.floor(b / win)))
            k1 = min(nwin - 1, int(math.ceil(e / win)) - 1)
            for k in range(k0, k1 + 1):
                ov = min(e, (k + 1) * win) - max(b, k * win)
                if ov > 0 and ov >= need:
                    rows.append((r, k, name))
    return pd.DataFrame(rows, columns=["recording", "clip", "species_code"]).drop_duplicates()


def as_set(df):
    return set(map(tuple, df[["recording", "clip", "species_code"]].itertuples(index=False)))


def test_n_clips_rounding():
    spec = ClipSpec()
    d = pd.Series([59.99, 59.94, 60.0, 2.99, 2.94, 3.0, 10.0])
    assert list(n_clips(d.round(1), spec)) == [20, 19, 20, 1, 0, 1, 3]


def test_presence_on_fixture(package_dir):
    pkg = load_package(package_dir)
    ann = select_annotations(pkg.annotations)
    present, unplaced = presence(ann, pkg.recordings)
    got = as_set(present)
    r1, r2, r3 = (
        f"{s}.flac" for s in ("ST01_P01_20210919_193000", "ST01_P02_20210920_050000", "ST02_P03_20220101_000000")
    )
    assert got == {
        (r1, 0, "den_nan"),
        (r1, 1, "den_nan"),
        (r1, 1, "aves_unid"),
        (r1, 3, "lep_ver"),
        (r1, 19, "gal_gal"),
        (r2, 0, "lep_ver"),
        (r3, 0, "anura_unid"),
        (r3, 1, "den_nan"),
    }
    assert list(unplaced.selection) == [1] and unplaced.recording.iat[0] == r2


def test_build_clips_tables(package_dir):
    res = build_clips(load_package(package_dir))
    assert len(res.grid) == 20 + 3 + 2
    assert res.labels.clip_id.is_unique
    assert res.labels.clip_id.iat[1] == "ST01_P01_20210919_193000_0003000"
    # identified taxa first (wild, then domestic), unidentified last
    codes = [c for c in res.labels.columns if c in {"den_nan", "lep_ver", "gal_gal", "aves_unid", "anura_unid"}]
    assert codes[-2:] == ["aves_unid", "anura_unid"] and codes.index("gal_gal") == 2
    s = res.classes.set_index("species_code")
    assert s.clips.to_dict() == {"lep_ver": 2, "den_nan": 3, "gal_gal": 1, "aves_unid": 1, "anura_unid": 1}
    # den_nan in R1 clip 1 shares it with an unidentified bird: alone among identified taxa, not alone at all
    assert s.at["den_nan", "clips_only_identified"] == 3
    assert s.at["den_nan", "clips_only_any"] == 2
    empty = res.labels[res.labels.n_labels == 0]
    assert len(empty) == len(res.grid) - 7


def test_filters_and_positive_only(package_dir):
    pkg = load_package(package_dir)
    # the domestic chicken is in the domestic group, not among the birds (as in the paper)
    res = build_clips(pkg, groups=("birds",), kinds=("species", "domestic"), positive_only=True)
    assert set(res.classes.species_code) == {"lep_ver"}
    res = build_clips(pkg, groups=("birds", "domestic"), kinds=("species", "domestic"), positive_only=True)
    assert set(res.classes.species_code) == {"lep_ver", "gal_gal"}
    assert len(res.labels) == 3 and (res.labels.n_labels > 0).all()


def test_min_overlap_and_hop(package_dir):
    pkg = load_package(package_dir)
    ann = select_annotations(pkg.annotations)
    r1 = "ST01_P01_20210919_193000.flac"
    # a 2.2-s box overlapping clip 0 by 0.2 s and clip 1 by 2.0 s
    rec = pd.DataFrame({"recording": ["r"], "duration_s": [60.0]})
    one = pd.DataFrame(
        {
            "recording": ["r"],
            "begin_time_s": [2.8],
            "end_time_s": [5.0],
            "species_code": ["x"],
            "kind": ["species"],
            "group": ["birds"],
        }
    )
    assert as_set(presence(one, rec, ClipSpec(min_overlap=0.0))[0]) == {("r", 0, "x"), ("r", 1, "x")}
    assert as_set(presence(one, rec, ClipSpec(min_overlap=0.5))[0]) == {("r", 1, "x")}
    # boxes shorter than 2 * min_overlap need half their own length: 2.5-3.5 (0.5 s each side) stays in both
    p, _ = presence(ann, pkg.recordings, ClipSpec(min_overlap=0.6))
    assert {(r1, 0, "den_nan"), (r1, 1, "den_nan"), (r1, 1, "aves_unid")} <= as_set(p)
    # 50% overlap: clips start every 1.5 s
    p, _ = presence(ann, pkg.recordings, ClipSpec(hop=1.5))
    assert {(r1, 0, "den_nan"), (r1, 1, "den_nan"), (r1, 2, "den_nan")} <= as_set(p)
    assert n_clips([60.0], ClipSpec(hop=1.5))[0] == 39


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("min_overlap", [0.0, 0.5])
def test_matches_reference(seed, min_overlap):
    """The vectorised rule gives exactly the clips of the loop used for the paper's figures."""
    rng = np.random.default_rng(seed)
    n_rec = 40
    rec = pd.DataFrame(
        {
            "recording": [f"r{i}" for i in range(n_rec)],
            "duration_s": rng.choice([59.99, 59.95, 60.0, 30.04, 12.0, 7.3], n_rec),
        }
    )
    rows = []
    for r, d in zip(rec.recording, rec.duration_s):
        for _ in range(rng.integers(1, 30)):
            b = rng.choice([rng.uniform(0, d), float(rng.integers(0, int(d) // 3 + 1) * 3)])
            e = min(d, b + rng.choice([rng.uniform(0.01, 4), 3.0, 0.05]))
            if e > b:
                rows.append((r, round(b, 9), round(e, 9), f"sp{rng.integers(0, 12)}"))
    ann = pd.DataFrame(rows, columns=["recording", "begin_time_s", "end_time_s", "species_code"])
    ann["kind"], ann["group"] = "species", "birds"
    got, _ = presence(ann, rec, ClipSpec(min_overlap=min_overlap))
    assert as_set(got) == as_set(reference_clip_table(rec, ann, min_overlap=min_overlap))


def test_rejects_bad_spec():
    with pytest.raises(ValueError):
        ClipSpec(length=0)
    with pytest.raises(ValueError):
        ClipSpec(min_overlap=-1)
