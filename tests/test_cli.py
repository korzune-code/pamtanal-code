import json

import pandas as pd
import soundfile as sf

from pamtanal import clips_cli, validate_cli


def test_clips_cli_writes_tables_and_audio(package_dir, tmp_path):
    out = tmp_path / "clips"
    assert clips_cli.main([str(package_dir), str(out), "--workers", "2"]) == 0
    t = pd.read_csv(out / "clips.csv")
    assert len(t) == 25
    assert {"clip_id", "audio_path", "padded_s", "n_labels", "den_nan", "aves_unid"} <= set(t.columns)
    for path in t.audio_path:
        info = sf.info(out / "audio" / path)
        assert info.frames == 3 * 8000 and info.samplerate == 8000 and info.subtype == "PCM_16"
    # 59.99 s rounds to 60.0 s: the last clip of R1 runs 0.01 s past the file and is padded
    last = t[t.clip_id == "ST01_P01_20210919_193000_0057000"].iloc[0]
    assert abs(last.padded_s - 0.01) < 1e-9 and last.gal_gal == 1
    assert t.padded_s.gt(0).sum() == 1
    # the clip holds the recording's own samples
    src, _ = sf.read(package_dir / "stations" / "ST01" / "recordings" / "ST01_P01_20210919_193000.flac", dtype="int16")
    clip, _ = sf.read(out / "audio" / t.audio_path.iat[1], dtype="int16")
    assert (clip == src[24000:48000]).all()
    s = json.loads((out / "settings.json").read_text(encoding="utf-8"))
    assert s["rule"] == {"length": 3.0, "hop": 3.0, "min_overlap": 0.0, "round_decimals": 1}
    assert s["counts"]["annotations_in_no_clip"] == 1
    assert len(pd.read_csv(out / "unplaced.csv")) == 1
    # a second run keeps the clips already written
    mtime = (out / "audio" / t.audio_path.iat[0]).stat().st_mtime_ns
    assert clips_cli.main([str(package_dir), str(out)]) == 0
    assert (out / "audio" / t.audio_path.iat[0]).stat().st_mtime_ns == mtime


def test_clips_cli_no_audio_and_bad_args(package_dir, tmp_path, capsys):
    out = tmp_path / "c"
    assert clips_cli.main([str(package_dir), str(out), "--no-audio", "--groups", "anurans"]) == 0
    assert not (out / "audio").exists()
    t = pd.read_csv(out / "clips.csv")
    assert "lep_ver" not in t.columns and "den_nan" in t.columns
    assert clips_cli.main([str(tmp_path), str(out)]) == 2  # not a package


def test_validate_cli(package_dir, tmp_path):
    out = tmp_path / "report"
    assert validate_cli.main([str(package_dir), "--out", str(out), "--checksums"]) == 0
    t = pd.read_csv(out / "table3.csv")
    assert len(t) == 11 and (t.status == "pass").all()
    assert "| Time bounds |" in (out / "report.md").read_text(encoding="utf-8")
    assert validate_cli.main([str(package_dir), "--only", "nope"]) == 2
