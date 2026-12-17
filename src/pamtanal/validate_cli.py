"""pamtanal-validate: integrity and consistency checks of a PAMtanal package.

    pamtanal-validate PACKAGE                     # every check, audio decoded in full
    pamtanal-validate PACKAGE --out report/       # also writes report.md, report.json, table3.csv
    pamtanal-validate PACKAGE --skip-audio --only time,freq,codes

Exit status: 0 if every check that ran passed, 1 if any failed, 2 if the package cannot be read.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .package import PackageError, load_package
from .validate import KEYS, Check, Options, read_flags, run_checks


def summary_table(checks: list[Check]) -> list[str]:
    lines = [
        "| Check | Criterion | Records checked | Failures | Status |",
        "| :---- | :---- | ----: | ----: | :---- |",
    ]
    for c in checks:
        name = c.name + (" (extra)" if c.extra else "")
        checked = "—" if c.skipped else f"{c.checked:,} {c.unit}"
        failed = "—" if c.skipped else f"{c.failed:,}"
        lines.append(f"| {name} | {c.criterion} | {checked} | {failed} | {c.status} |")
    return lines


def details(checks: list[Check]) -> list[str]:
    lines = []
    for c in checks:
        if not (c.note or c.skipped or c.examples):
            continue
        lines += [f"## {c.name}", ""]
        if c.skipped:
            lines.append(f"Skipped: {c.skipped}.")
        if c.note:
            lines.append(f"Note: {c.note}.")
        if c.examples:
            more = f" (first {len(c.examples)} of {c.failed:,})" if c.failed > len(c.examples) else ""
            lines += ["", f"Failures{more}:", ""] + [f"- {e}" for e in c.examples]
        lines.append("")
    return lines


def report(pkg, checks: list[Check], elapsed: float) -> str:
    head = [
        f"# Validation of `{pkg.name}` {pkg.version}".rstrip(),
        "",
        f"pamtanal-validate {__version__}, {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC, "
        f"{elapsed:.0f} s. Package: `{pkg.root}`.",
        "",
        f"{len(pkg.recordings):,} recordings, {len(pkg.annotations):,} annotations, "
        f"{len(pkg.sites):,} recording points.",
        "",
    ]
    return "\n".join(head + summary_table(checks) + [""] + details(checks))


def table3_csv(checks: list[Check]) -> str:
    """The rows of Supplementary Table 3 (extras left out)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["check", "criterion", "records_checked", "unit", "failures", "status"])
    for c in checks:
        if not c.extra:
            w.writerow(
                [c.name, c.criterion, "" if c.skipped else c.checked, c.unit, "" if c.skipped else c.failed, c.status]
            )
    return buf.getvalue()


def report_json(pkg, checks: list[Check], opt: Options) -> str:
    options = {k: sorted(v) if isinstance(v, (set, frozenset)) else v for k, v in vars(opt).items() if k != "progress"}
    return (
        json.dumps(
            {
                "tool": "pamtanal-validate",
                "version": __version__,
                "package": {"name": pkg.name, "version": pkg.version, "root": str(pkg.root.resolve())},
                "options": options,
                "checks": [c.as_dict() for c in checks],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pamtanal-validate",
        description=__doc__.split("\n\n")[0],
        epilog=__doc__.split("\n\n", 1)[1],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("package", type=Path, help="package root, the folder with datapackage.json")
    p.add_argument("--out", type=Path, help="folder for report.md, report.json and table3.csv")
    p.add_argument("--only", help=f"comma-separated checks to run: {','.join(KEYS)}")
    p.add_argument("--skip-audio", action="store_true", help="do not decode the audio files")
    p.add_argument("--checksums", action="store_true", help="verify checksums.sha256 (reads every file)")
    p.add_argument(
        "--curation-flags",
        type=Path,
        help="recordings flagged with voice or music in the curation records "
        "(CSV with a 'recording' column, or one name per line)",
    )
    p.add_argument("--no-raven-labels", action="store_true", help="do not compare the Raven Label with species_code")
    p.add_argument("--time-tol", type=float, default=Options.time_tol, help="s, slack on end_time_s <= duration_s")
    p.add_argument(
        "--duration-tol", type=float, default=Options.duration_tol, help="s, audio length against duration_s"
    )
    p.add_argument("--workers", type=int, default=None, help="parallel files (default: CPU count)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _progress(key: str, n: int, total: int) -> None:
    print(f"\r    {n:,}/{total:,}", end="\n" if n == total else "", flush=True)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    only = None
    if args.only:
        only = {k.strip() for k in args.only.split(",") if k.strip()}
        unknown = only - set(KEYS)
        if unknown:
            print(
                f"pamtanal-validate: unknown checks {sorted(unknown)}; choose from {', '.join(KEYS)}", file=sys.stderr
            )
            return 2
    try:
        pkg = load_package(args.package)
    except PackageError as e:
        print(f"pamtanal-validate: {e}", file=sys.stderr)
        return 2
    opt = Options(
        time_tol=args.time_tol,
        duration_tol=args.duration_tol,
        raven_labels=not args.no_raven_labels,
        audio=not args.skip_audio,
        checksums=args.checksums,
        workers=args.workers,
        curation_flags=read_flags(args.curation_flags) if args.curation_flags else None,
        progress=_progress,
    )

    for stream in (sys.stdout, sys.stderr):  # the summary has ≤ and ±, which a Windows console code page lacks
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    start = time.time()
    checks = run_checks(pkg, opt, only, on_check=lambda key: print(f"  {key} ...", flush=True))
    elapsed = time.time() - start
    print("\n" + "\n".join(summary_table(checks)))
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.md").write_text(report(pkg, checks, elapsed), encoding="utf-8")
        (args.out / "table3.csv").write_text(table3_csv(checks), encoding="utf-8")
        (args.out / "report.json").write_text(report_json(pkg, checks, opt), encoding="utf-8")
        print(f"\nreport written to {args.out}")
    return 1 if any(c.status == "FAIL" for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
