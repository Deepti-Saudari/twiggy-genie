"""Reproducible dataset setup and verification helper for Twiggy Genie (T13).

Because ``twiggy_genie_v1/README.md`` does not declare a public redistribution
license, the raw competition dataset stays untracked in Git. On a fresh clone,
obtain the official ``twiggy_genie_v1`` archive or folder from the competition
organizers and run this script to install and verify it safely.

Usage (from project root):
    python scripts/setup_dataset.py --verify
    python scripts/setup_dataset.py --source path/to/twiggy_genie_v1.zip --dest twiggy_genie_v1
    python scripts/setup_dataset.py --source path/to/twiggy_genie_v1 --dest twiggy_genie_v1 --seed
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import zipfile
from pathlib import Path

REQUIRED_FILES = (
    "README.md",
    "restaurants.json",
    "restaurants.csv",
    "dishes.json",
    "dishes.csv",
    "intents.json",
)


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Extract a zip archive while rejecting path-traversal entries."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        # Reject any traversal or absolute path BEFORE inspecting wrapper prefixes.
        for info in members:
            raw_path = Path(info.filename)
            if raw_path.is_absolute() or any(p == ".." for p in raw_path.parts):
                raise ValueError(f"Unsafe archive entry rejected: {info.filename!r}")
        # Detect common single top-level wrapper directory (e.g. twiggy_genie_v1/...).
        top_levels = {Path(m.filename).parts[0] for m in members if Path(m.filename).parts}
        strip_prefix = (
            len(top_levels) == 1
            and next(iter(top_levels)) not in (".", "..")
            and all(len(Path(m.filename).parts) > 1 for m in members)
        )

        for info in members:
            parts = Path(info.filename).parts
            rel_parts = parts[1:] if strip_prefix else parts
            if not rel_parts or any(p in ("..", "") for p in rel_parts):
                raise ValueError(f"Unsafe archive entry rejected: {info.filename!r}")
            target = (dest_dir / Path(*rel_parts)).resolve()
            if not target.is_relative_to(dest_dir.resolve()):
                raise ValueError(f"Archive path escapes destination: {info.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)


def _copy_dataset_dir(src_dir: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for name in REQUIRED_FILES:
        src = src_dir / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing required dataset file in source: {src}")
        shutil.copy2(src, dest_dir / name)


def verify_dataset_dir(dataset_dir: Path) -> dict[str, int]:
    """Validate all 6 dataset files and canonical record counts/relationships."""
    if not dataset_dir.is_dir():
        raise FileNotFoundError(f"Dataset directory does not exist: {dataset_dir}")

    missing = [name for name in REQUIRED_FILES if not (dataset_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing required dataset files: {missing}")

    restaurants = json.loads((dataset_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    intents = json.loads((dataset_dir / "intents.json").read_text(encoding="utf-8"))

    if len(restaurants) != 120:
        raise ValueError(f"Expected 120 restaurants, found {len(restaurants)}.")
    if len(dishes) != 3000:
        raise ValueError(f"Expected 3000 dishes, found {len(dishes)}.")
    if len(intents) != 40:
        raise ValueError(f"Expected 40 sample intents, found {len(intents)}.")

    rest_ids = {r["id"] for r in restaurants}
    if len(rest_ids) != 120:
        raise ValueError("Duplicate restaurant IDs detected.")
    dish_ids = {d["id"] for d in dishes}
    if len(dish_ids) != 3000:
        raise ValueError("Duplicate dish IDs detected.")
    orphans = [d["id"] for d in dishes if d.get("restaurant_id") not in rest_ids]
    if orphans:
        raise ValueError(f"Found {len(orphans)} dishes with unknown restaurant_id.")

    return {
        "files": len(REQUIRED_FILES),
        "restaurants": len(restaurants),
        "dishes": len(dishes),
        "intents": len(intents),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install and verify the official Twiggy Genie dataset."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=None,
        help="Path to the officially provided twiggy_genie_v1 directory or ZIP archive.",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path("twiggy_genie_v1"),
        help="Destination directory (defaults to twiggy_genie_v1).",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify an already-installed dataset directory without copying.",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        help="Run the idempotent database seeder after verification.",
    )
    args = parser.parse_args(argv)

    try:
        if args.source is not None:
            if not args.source.exists():
                raise FileNotFoundError(f"Source path not found: {args.source}")
            if args.source.is_file() and args.source.suffix.lower() == ".zip":
                _safe_extract_zip(args.source, args.dest)
            elif args.source.is_dir():
                if args.source.resolve() != args.dest.resolve():
                    _copy_dataset_dir(args.source, args.dest)
            else:
                raise ValueError(
                    f"Unsupported source (expected directory or .zip): {args.source}"
                )
        elif not args.verify:
            parser.error("Provide --source <dir|zip> or --verify.")

        stats = verify_dataset_dir(args.dest)
        print(
            f"Dataset verified at {args.dest}: "
            f"{stats['files']} files, {stats['restaurants']} restaurants, "
            f"{stats['dishes']} dishes, {stats['intents']} intents."
        )

        if args.seed:
            repo_root = Path(__file__).resolve().parent.parent
            if str(repo_root) not in sys.path:
                sys.path.insert(0, str(repo_root))
            from backend.app.seed import main as seed_main

            return int(seed_main(["--dataset-dir", str(args.dest)]))
        return 0
    except Exception as exc:
        print(f"Dataset setup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
