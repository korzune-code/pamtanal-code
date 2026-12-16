"""Read a PAMtanal Frictionless Data Package from disk.

Only the released files are used: ``datapackage.json``, ``tables/*.csv`` and
``stations/<STATION>/{recordings,annotations}/``. Nothing is ever written to the package.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

#: columns read as text, whatever they look like (codes such as "001" must not become numbers)
TEXT_COLUMNS = {
    "station", "site", "recording", "label_file", "recording_date", "recording_time",
    "species_code", "kind", "scientific_name", "class", "order", "family", "species_present",
    "biome", "subregion", "state", "recorder", "period_start", "period_end", "status",
    "checklist", "group", "full_name", "municipality", "habitat", "schedule", "annotation_scope",
    "annotated_taxa", "intensity",
}
BOOLEAN_COLUMNS = {"exhaustive", "reviewed"}

#: kinds published in the release (Supplementary Table 2)
RELEASE_KINDS = ("species", "domestic", "unidentified")
IDENTIFIED_KINDS = ("species", "domestic")

#: analysis groups used in the paper (Figures 3 and 4, Supplementary Table 1)
CLASS_GROUP = {"Aves": "birds", "Amphibia": "anurans", "Mammalia": "mammals", "Reptilia": "reptiles"}
GROUPS = ("birds", "anurans", "mammals", "reptiles", "domestic")

RAVEN_SUFFIX = ".Table.1.selections.txt"


class PackageError(RuntimeError):
    """The folder is not a readable PAMtanal package."""


def _parse_bool(s: pd.Series) -> pd.Series:
    m = s.astype(str).str.strip().str.lower().map({"true": True, "false": False, "1": True, "0": False})
    if m.isna().any():
        bad = sorted(set(s[m.isna()].astype(str)))[:5]
        raise PackageError(f"column {s.name!r} has non-boolean values: {bad}")
    return m.astype(bool)


def read_table(path: Path) -> pd.DataFrame:
    """A package CSV with text columns kept as text (empty -> "") and booleans parsed."""
    head = pd.read_csv(path, nrows=0, encoding="utf-8").columns
    dtype = {c: str for c in head if c in TEXT_COLUMNS or c in BOOLEAN_COLUMNS}
    # only an empty field is missing: "NA" or "nan" could be a code
    df = pd.read_csv(path, dtype=dtype, keep_default_na=False, na_values=[""],
                     encoding="utf-8", low_memory=False)
    for c in dtype:
        df[c] = df[c].fillna("")
    for c in head:
        if c in BOOLEAN_COLUMNS:
            df[c] = _parse_bool(df[c])
    return df


def stem(filename: str) -> str:
    """``ST09_P34_20210919_193000.flac`` or its Raven table -> ``ST09_P34_20210919_193000``."""
    if filename.endswith(RAVEN_SUFFIX):
        return filename[: -len(RAVEN_SUFFIX)]
    return filename.rsplit(".", 1)[0] if "." in filename else filename


def group_of(kind: pd.Series, cls: pd.Series) -> pd.Series:
    """Analysis group of each annotation: domestic animals by kind, the rest by class."""
    g = cls.map(CLASS_GROUP)
    g = g.where(kind.ne("domestic"), "domestic")
    return g.fillna("")


@dataclass
class Package:
    root: Path
    descriptor: dict
    annotations: pd.DataFrame
    recordings: pd.DataFrame
    sites: pd.DataFrame
    species: pd.DataFrame | None = None
    extra_tables: dict[str, pd.DataFrame] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return str(self.descriptor.get("name", self.root.name))

    @property
    def version(self) -> str:
        return str(self.descriptor.get("version", ""))

    def audio_path(self, station: str, recording: str) -> Path:
        return self.root / "stations" / station / "recordings" / recording

    def raven_path(self, station: str, label_file: str) -> Path:
        return self.root / "stations" / station / "annotations" / label_file

    def schema_fields(self, table: str) -> list[str] | None:
        """Field names declared for ``tables/<table>.csv`` in ``datapackage.json``."""
        for res in self.descriptor.get("resources", []):
            if res.get("name") == table or res.get("path") == f"tables/{table}.csv":
                return [f["name"] for f in res.get("schema", {}).get("fields", [])]
        return None


def load_package(root: str | Path) -> Package:
    """Load the package rooted at *root* (the folder that holds ``datapackage.json``)."""
    root = Path(root)
    dp = root / "datapackage.json"
    if not dp.is_file():
        raise PackageError(f"{root} has no datapackage.json; give the package root folder")
    descriptor = json.loads(dp.read_text(encoding="utf-8"))
    t = root / "tables"
    missing = [n for n in ("annotations", "recordings", "sites") if not (t / f"{n}.csv").is_file()]
    if missing:
        raise PackageError(f"missing tables in {t}: {', '.join(missing)}")
    species = read_table(t / "species.csv") if (t / "species.csv").is_file() else None
    return Package(
        root=root,
        descriptor=descriptor,
        annotations=read_table(t / "annotations.csv"),
        recordings=read_table(t / "recordings.csv"),
        sites=read_table(t / "sites.csv"),
        species=species,
    )
