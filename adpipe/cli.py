"""Command line entry point.

    python -m adpipe render scripts/            # every *.yaml in the folder
    python -m adpipe render scripts/foo.yaml    # one script
    python -m adpipe check scripts/             # compliance only, no rendering
"""
from __future__ import annotations

import argparse
import csv
import logging
import sys
import time
from pathlib import Path

from .compliance import check
from .models import AdScript
from .pipeline import Settings, render_batch


def _collect(targets: list[str]) -> list[Path]:
    paths: list[Path] = []
    for t in targets:
        p = Path(t)
        if p.is_dir():
            paths += sorted(x for x in p.glob("*.y*ml") if not x.name.startswith("_"))
        else:
            paths.append(p)
    return paths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="adpipe", description="Approved scripts -> vertical video ads")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render", help="Render scripts to MP4")
    r.add_argument("targets", nargs="+", help="Script files or folders")
    r.add_argument("--out", default="out", help="Output folder (default: out)")
    r.add_argument("--tts", default="flite", choices=["flite", "elevenlabs"])
    r.add_argument("--workers", type=int, default=1, help="Videos rendered in parallel")
    r.add_argument("--force", action="store_true", help="Re-render even if unchanged")
    r.add_argument("--keep-work", action="store_true", help="Keep temp files for debugging")

    c = sub.add_parser("check", help="Run compliance checks only")
    c.add_argument("targets", nargs="+")

    ap.add_argument("--root", default=".", help="Project root (config/ and assets/)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    root = Path(args.root).resolve()
    paths = _collect(args.targets)
    if not paths:
        print("No scripts found", file=sys.stderr)
        return 2

    if args.cmd == "check":
        s = Settings(root=root, out_dir=root / "out")
        rules = s.rules()
        bad = 0
        for p in paths:
            try:
                rep = check(AdScript.load(p), rules)
            except Exception as e:  # noqa: BLE001
                print(f"INVALID  {p.name}: {e}")
                bad += 1
                continue
            status = "OK      " if rep.ok else "REJECTED"
            bad += not rep.ok
            print(f"{status} {p.name}  {'; '.join(rep.errors + rep.warnings)}")
        return 1 if bad else 0

    s = Settings(root=root, out_dir=Path(args.out).resolve(), tts=args.tts,
                 workers=args.workers, force=args.force, keep_work=args.keep_work)
    t0 = time.time()
    results = render_batch(paths, s)
    elapsed = time.time() - t0

    report = s.out_dir / "report.csv"
    with report.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "status", "duration_s", "render_s", "output", "issues"])
        for x in sorted(results, key=lambda r: r.id):
            w.writerow([x.id, x.status, x.duration, x.seconds_taken, x.output or "", "; ".join(x.issues)])

    counts = {k: sum(r.status == k for r in results) for k in ("rendered", "skipped", "rejected", "failed")}
    print(f"\nDone in {elapsed:.1f}s  " + "  ".join(f"{k}: {v}" for k, v in counts.items()))
    print(f"Report: {report}")
    return 1 if counts["failed"] else 0
