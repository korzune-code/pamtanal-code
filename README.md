# pamtanal-code

Code that accompanies the PAMtanal Data Descriptor. Both tools read the released package
alone (the folder with `datapackage.json`) and never write to it.

- **`pamtanal-clips`** regenerates the fixed-length clips used in the paper: the audio clips
  and a label table with one row per clip and one column per species code.
- **`pamtanal-validate`** runs the integrity and consistency checks of Supplementary Table 3
  and writes a report.

## Install

Python 3.10 or newer.

```
pip install .
```

or, with [uv](https://docs.astral.sh/uv/), `uv sync` and prefix the commands below with `uv run`.

## pamtanal-clips

```
pamtanal-clips PAMtanal/ clips/                 # 3-s clips: tables and FLAC audio
pamtanal-clips PAMtanal/ clips/ --no-audio      # tables only
pamtanal-clips PAMtanal/ clips/ --length 5 --hop 2.5 --min-overlap 0.5 --groups birds,anurans
```

### Window and Windows executable

`pamtanal-clips-gui` opens a window with the same options: choose the package and output
folders, press *Generate clips*, follow the progress, and cancel at any time (clips already
written are kept; generating again resumes).

For Windows there is a standalone executable, `pamtanal-clips-<version>.exe`, that needs no
Python. Double-clicked it opens the window; with arguments it is the command line:

```
pamtanal-clips-0.1.0.exe D:\PAMtanal D:\clips --no-audio
```

Build it with `powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1`, which writes
`dist\pamtanal-clips-<version>.exe` and its SHA-256 checksum.

### The rule

With the default settings the tool reproduces the clip counts of Figures 3 and 4 and
Supplementary Table 1:

- each recording is divided into consecutive, non-overlapping 3-s clips starting at 0 s, so a
  one-minute recording yields 20 clips;
- recording durations are rounded to 0.1 s before the division (a file of 59.99 s yields 20
  clips), and a final piece shorter than 3 s is not a clip;
- a species is present in a clip when at least one of its annotations overlaps the clip, by any
  amount, so an annotation that crosses a clip boundary marks both clips.

| Option | Default | Meaning |
| :-- | :-- | :-- |
| `--length` | 3 | clip length, s |
| `--hop` | the length | distance between clip starts, s; smaller than the length for overlapping clips |
| `--min-overlap` | 0 | minimum overlap for presence, s; an annotation shorter than twice this value needs to overlap the clip by half its own duration |
| `--round-decimals` | 1 | decimals the durations are rounded to before clipping; `none` to keep them as published |
| `--groups` | all | `birds`, `anurans`, `mammals`, `reptiles`, `domestic` (domestic animals by `kind`, the rest by `class`) |
| `--kinds` | all | `species`, `domestic`, `unidentified` |
| `--positive-only` | off | keep only clips with at least one label |
| `--all-recordings` | off | keep recordings with `exhaustive = false` (none in the release) |
| `--format` | `flac` | `flac` or `wav`; the bit depth of the source is kept |

### Output

| File | Content |
| :-- | :-- |
| `clips.csv` | one row per clip: `clip_id`, recording, station, site, clip index, `start_s`, `end_s`, `audio_path`, `padded_s`, `exhaustive`, `reviewed`, `n_labels`, then one 0/1 column per species code |
| `classes.csv` | one row per code: scientific name, kind, group, class, order, family, annotations, recordings, stations, `clips`, `clips_only_identified`, `clips_only_any` |
| `unplaced.csv` | annotations that touch no clip (those lying in the final piece shorter than a clip) |
| `settings.json` | the rule, the selection, the package name, version and checksum of `annotations.csv`, and the counts |
| `audio/<STATION>/<clip_id>.flac` | the clips, sample-exact copies of the recording |

`clip_id` is the recording stem followed by the clip start in milliseconds, e.g.
`ST09_P34_20210919_193000_0003000`. A clip that runs past the end of its file (the duration
was rounded up) is padded with silence to full length, and `padded_s` says by how much.

`clips_only_identified` counts the clips in which the code is the only taxon identified to
species (the dark columns of Figure 4); `clips_only_any` counts the clips in which nothing else
was annotated, unidentified birds and anurans included.

**Negatives.** Every published recording was exhaustively annotated for birds and anurans,
so a clip with no bird or anuran column set, including the unidentified codes `aves_unid` and
`anura_unid`, is a true negative for these groups. It is not a negative for mammals or
reptiles, which were not searched for exhaustively. Drop the unidentified columns only after
using them to exclude clips from the negatives.

**Splits.** Clips of the same recording point share background noise, recorder and often
individuals; split by `site` or `station`, not by clip.

Audio writing can be interrupted and resumed: clips already on disk are kept unless
`--overwrite` is given.

## pamtanal-validate

```
pamtanal-validate PAMtanal/ --out report/
pamtanal-validate PAMtanal/ --skip-audio --only time,freq,codes
```

Exit status 0 when every check that ran passed, 1 when any failed, 2 when the package cannot
be read. `report/` receives `report.md` (summary table and failure examples), `report.json`
(everything) and `table3.csv` (the rows of Supplementary Table 3).

| Check | Criterion |
| :-- | :-- |
| File pairing | every annotation has its recording; every recording has its audio and selection table, with the same stem; no unlisted file |
| Time bounds | 0 ≤ `begin_time_s` < `end_time_s` ≤ `duration_s` |
| Frequency bounds | 0 ≤ `low_freq_hz` < `high_freq_hz` ≤ `sample_rate`/2 |
| Degenerate boxes | no zero duration or zero bandwidth |
| Duplicates | no two annotations with the same recording, bounds and code; no repeated `selection` |
| Audio integrity | every file decodes in full; sample rate, channels and duration (± 0.001 s) match `recordings.csv` |
| Derived columns | `n_annotations`, `species_present` (recordings), `period_start`, `period_end`, `n_recordings`, `n_annotations`, `total_duration_h` (sites) and the counts of `species.csv`, clips included, recomputed from `annotations.csv` |
| Raven tables | same `Selection` numbers, bounds and `Label` (= `species_code`) as `annotations.csv` |
| Dates and times | station, site, `recording_date` and `recording_time` match the stem `STATION_SITE_YYYYMMDD_HHMMSS` |
| Codes | `species_code` and `scientific_name` map one to one; unidentified codes carry no name |
| Voice and music | no voice or music label in the package; with `--curation-flags FILE`, no recording flagged in the curation records |
| Schema (extra) | tables match `datapackage.json`; `kind` is a release kind; identified taxa carry name, class, order and family |
| Review marks (extra) | `exhaustive` and `reviewed` are true in every recording |
| Checksums (extra, `--checksums`) | every file matches `checksums.sha256` and every file is listed |

## Tests

```
uv run pytest
```

The tests build a small synthetic package with the edge cases of the clip rule (annotations
on and across clip boundaries, a 59.99-s file, a trailing piece) and check each validation
fault. `tests/test_clips.py::test_matches_reference` compares the vectorised rule with the
loop used to draw the paper's figures.

## License

MIT. The dataset itself is released under CC BY 4.0.
