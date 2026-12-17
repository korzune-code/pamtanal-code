import pandas as pd
import pytest
from conftest import edit_table, write_checksums

from pamtanal.package import load_package
from pamtanal.validate import Options, read_flags, run_checks

R1 = "ST01_P01_20210919_193000"


def results(root, **opt):
    checks = run_checks(load_package(root), Options(**{"checksums": True, **opt}))
    return {c.key: c for c in checks}


def failing(root, **opt):
    return {k for k, c in results(root, **opt).items() if c.status == "FAIL"}


def test_clean_package_passes(package_dir):
    r = results(package_dir)
    assert {k: c.status for k, c in r.items() if c.status != "pass"} == {}
    assert r["time"].checked == 9 and r["audio"].checked == 3 and r["raven"].checked == 3
    assert r["codes"].checked == 5
    # 3 recordings + 3 sites + 3 species rows
    assert r["derived"].checked == 9
    assert r["checksums"].checked > 10


def test_skips(package_dir):
    r = {c.key: c for c in run_checks(load_package(package_dir), Options(audio=False))}
    assert r["audio"].status == "skipped" and r["checksums"].status == "skipped"


def _first_row_of_r1(df):
    return (df.recording == f"{R1}.flac") & (df.selection == "1")


def _set(row_filter, col, value):
    def fn(df):
        df.loc[row_filter(df), col] = value
        return df

    return fn


@pytest.mark.parametrize(
    "col,value,expect",
    [
        ("end_time_s", "60.5", {"time", "derived", "raven"}),  # past the end (59.99 s)
        ("begin_time_s", "-0.1", {"time", "raven"}),
        ("high_freq_hz", "4500.0", {"freq", "raven"}),  # Nyquist is 4000 Hz
        ("low_freq_hz", "3000.0", {"freq", "degenerate", "raven"}),  # zero bandwidth
        ("recording_date", "2021-09-18", {"dates"}),
        ("scientific_name", "Dendropsophus minutus", {"codes"}),
        ("class", "", {"schema"}),
    ],
)
def test_annotation_faults(package_dir, col, value, expect):
    edit_table(package_dir, "annotations", _set(_first_row_of_r1, col, value))
    got = failing(package_dir, checksums=False) - {"checksums"}
    # an end past 60 s also moves the clip counts in species.csv
    assert expect - {"derived"} <= got <= expect | {"derived"}


def test_duplicate_annotation(package_dir):
    def dup(df):
        extra = df.iloc[[0]].copy()
        extra["selection"] = "9"
        return pd.concat([df, extra])

    edit_table(package_dir, "annotations", dup)
    got = failing(package_dir, checksums=False)
    assert {"duplicates", "derived", "raven"} <= got


def test_missing_and_orphan_files(package_dir):
    audio = package_dir / "stations" / "ST01" / "recordings" / f"{R1}.flac"
    audio.rename(audio.with_name("ST01_P01_20210919_193001.flac"))
    r = results(package_dir, checksums=False)
    assert r["pairing"].failed == 2  # the recording without audio, and the unlisted file
    assert r["audio"].failed == 1


def test_raven_label_and_rows(package_dir):
    t = package_dir / "stations" / "ST02" / "annotations" / "ST02_P03_20220101_000000.Table.1.selections.txt"
    t.write_text(t.read_text(encoding="utf-8").replace("den_nan", "Dendropsophus nanus"), encoding="utf-8")
    assert failing(package_dir, checksums=False) == {"raven"}
    assert "raven" not in failing(package_dir, checksums=False, raven_labels=False)
    lines = t.read_text(encoding="utf-8").splitlines()
    t.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    r = results(package_dir, checksums=False, raven_labels=False)
    assert r["raven"].failed == 1 and "only in annotations.csv" in r["raven"].examples[0]


def test_derived_columns(package_dir):
    edit_table(package_dir, "recordings", _set(lambda df: df.recording == f"{R1}.flac", "n_annotations", "4"))
    edit_table(package_dir, "sites", _set(lambda df: df.site == "P03", "period_end", "2022-01-02"))
    edit_table(package_dir, "species", _set(lambda df: df.species_code == "den_nan", "clips", "4"))
    r = results(package_dir, checksums=False)
    assert r["derived"].failed == 3


def test_audio_duration_and_rate(package_dir):
    edit_table(package_dir, "recordings", _set(lambda df: df.site == "P02", "duration_s", "10.5"))
    edit_table(package_dir, "recordings", _set(lambda df: df.site == "P03", "sample_rate", "16000"))
    r = results(package_dir, checksums=False)
    assert r["audio"].failed == 2


def test_voice_and_marks(package_dir, tmp_path):
    edit_table(
        package_dir,
        "annotations",
        _set(lambda df: (df.recording == f"{R1}.flac") & (df.selection == "2"), "species_code", "human"),
    )
    edit_table(package_dir, "recordings", _set(lambda df: df.site == "P03", "reviewed", "false"))
    flags = tmp_path / "flags.txt"
    flags.write_text("ST02_P03_20220101_000000.flac\n", encoding="utf-8")

    r = results(package_dir, checksums=False, curation_flags=read_flags(flags))
    assert r["voice"].failed == 2  # R1 holds a 'human' box, R3 is flagged in the curation records
    assert r["marks"].failed == 1


def test_checksums_detect_change(package_dir):
    p = package_dir / "stations" / "ST01" / "metadata.json"
    p.write_text('{"changed": true}', encoding="utf-8")
    assert results(package_dir)["checksums"].failed == 1
    write_checksums(package_dir)
    assert results(package_dir)["checksums"].failed == 0


def test_recording_without_annotations_passes(tmp_path, monkeypatch):
    """An exhaustively annotated recording with no bird or anuran is a negative and ships (2026-12-17)."""
    import conftest

    empty = ("ST02", "P03", "ST02_P03_20220102_000000", 6.0)
    monkeypatch.setattr(conftest, "RECORDINGS", conftest.RECORDINGS + [empty])
    root = conftest.build_package(tmp_path / "pkg")
    rec = pd.read_csv(root / "tables" / "recordings.csv", dtype=str, keep_default_na=False)
    row = rec[rec.recording == f"{empty[2]}.flac"].iloc[0]
    assert row.n_annotations == "0" and row.species_present == ""
    r = results(root)
    assert {k: c.status for k, c in r.items() if c.status != "pass"} == {}
    assert r["raven"].checked == 4 and r["audio"].checked == 4


def test_second_recording_suffix_passes(tmp_path, monkeypatch):
    """A second recording of the same second at the same point carries _2 (2026-12-17)."""
    import conftest

    second = ("ST01", "P01", "ST01_P01_20210919_193000_2", 6.0)
    monkeypatch.setattr(conftest, "RECORDINGS", conftest.RECORDINGS + [second])
    r = results(conftest.build_package(tmp_path / "pkg"))
    assert r["dates"].status == "pass"
