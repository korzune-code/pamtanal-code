# pamtanal-code

Code that accompanies the PAMtanal Data Descriptor. Both tools read the released package
alone (the folder with `datapackage.json`) and never write to it.

- **`pamtanal-clips`** regenerates the fixed-length clips used in the paper: the audio clips
  and a label table with one row per clip and one column per species code.
- **`pamtanal-validate`** runs the integrity and consistency checks of Supplementary Table 3
  and writes a report.

## Install

With Python 3.10 or newer:

```
pipx install pamtanal          # or: pip install pamtanal
```

From a copy of this repository, `pip install .`, or with [uv](https://docs.astral.sh/uv/)
`uv sync` and prefix the commands below with `uv run`. Without Python, use the standalone
programs of each release (see *Window and standalone programs* below).

## pamtanal-clips

```
pamtanal-clips PAMtanal/ clips/                 # 3-s clips: tables and FLAC audio
pamtanal-clips PAMtanal/ clips/ --no-audio      # tables only
pamtanal-clips PAMtanal/ clips/ --length 5 --hop 2.5 --min-overlap 0.5 --groups birds,anurans
```

### Window and standalone programs

`pamtanal-clips-gui` opens a window with the same options: choose the package and output
folders, press *Generate clips*, follow the progress, and cancel at any time (clips already
written are kept; generating again resumes).

Each release also carries standalone programs that need no Python. Opened with no arguments
they show the window; given arguments they are the command line. Check a download against
`SHA256SUMS.txt`.

| System | File | Run it |
| :-- | :-- | :-- |
| Windows 10/11 | `pamtanal-clips-<version>-windows-x64.exe` | double-click; or `pamtanal-clips-<version>-windows-x64.exe D:\PAMtanal D:\clips` |
| macOS 11+, Apple silicon | `pamtanal-clips-<version>-macos-arm64.zip` | unzip, open *PAMtanal clips* (see below) |
| macOS 11+, Intel | `pamtanal-clips-<version>-macos-x86_64.zip` | as above |
| Linux x86-64, glibc 2.35+ (Ubuntu 22.04 or newer) | `pamtanal-clips-<version>-linux-x86_64.tar.gz` | `tar xzf` it, then `./pamtanal-clips` (window) or `./pamtanal-clips ~/PAMtanal ~/clips` |

The programs are not signed. **Windows** may show a SmartScreen notice the first time
(*More info* → *Run anyway*). **macOS** refuses to open an app from an unidentified
developer: right-click *PAMtanal clips* → *Open* → *Open*, once; or remove the quarantine flag
with `xattr -dr com.apple.quarantine "PAMtanal clips.app"`. On macOS the command line is
`"PAMtanal clips.app/Contents/MacOS/pamtanal-clips" ~/PAMtanal ~/clips`. The window on **Linux**
needs a desktop session; on a server, use the command line.

To build the program for the system you are on (PyInstaller cannot build for another system):

```
uv run --group build python packaging/build.py
```

It builds with PyInstaller, runs the result on a small synthetic package as a smoke test, and
writes the release file and its checksum to `dist/release/`. The GitHub workflow
(`.github/workflows/build.yml`) does this on Windows, macOS and Linux for every `v*` tag and
attaches the files to a draft release.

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
| Dates and times | station, site, `recording_date` and `recording_time` match the stem `STATION_SITE_YYYYMMDD_HHMMSS`, with an optional `_N` for a second recording of the same second |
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

## Citation

Cite the PAMtanal dataset (https://doi.org/10.5281/zenodo.25289416) and, when you use these tools, this software: GitHub's "Cite this repository" button reads `CITATION.cff`, and each release is archived in Zenodo with its own DOI.

## License

MIT. The dataset itself is released under CC BY 4.0.
