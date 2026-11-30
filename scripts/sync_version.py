#!/usr/bin/env python3
"""Keep every declared project version in step with ``version.txt``.

``version.txt`` is the single source of truth (for example ``v0.3.2``).  Several
build systems need a bare version string in their own manifest, so this script
rewrites those in place and can verify that they still agree:

============================  ==================================================
``library.json``              PlatformIO library metadata
``library.properties``        Arduino library metadata
``idf_component.yml``         ESP-IDF component manager manifest
``src/pyjet3d/__init__.py``   ``__version__`` fallback used when neither
                              ``version.txt`` nor installed metadata is present
============================  ==================================================

Usage::

    python scripts/sync_version.py              # rewrite the manifests
    python scripts/sync_version.py --check      # report drift, change nothing
    python scripts/sync_version.py --root DIR   # operate on another checkout

``--check`` exits with status 1 when anything is out of date, which is what
``.github/workflows/version-sync.yml`` uses on pull requests.  Status 2 means a
target file or its version literal is missing, so nothing could be verified.
The release workflow runs the script (not ``--check``) before building, so a
released sdist always carries a matching fallback version even if a manifest
commit lagged.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = "version.txt"

# Keep this in step with setup.py and .github/workflows/wheels.yml: an optional
# leading "v", three numeric components, optional pre-release/build suffix.
VERSION_RE = re.compile(r"^v?(\d+\.\d+\.\d+(?:[.-][0-9A-Za-z.-]+)?)$")


@dataclass(frozen=True)
class Target:
    """One file whose version literal must match ``version.txt``."""

    path: str
    #: Patterns tried in order; group 1 is everything except the version.
    patterns: Sequence[re.Pattern[str]]
    #: Human-readable description used in reports.
    description: str

    def find(self, text: str) -> re.Match[str] | None:
        for pattern in self.patterns:
            match = pattern.search(text)
            if match is not None:
                return match
        return None


TARGETS: tuple[Target, ...] = (
    Target(
        "library.json",
        (re.compile(r'(?m)(^[ \t]*"version"[ \t]*:[ \t]*")[^"\r\n]*(?=")'),),
        "PlatformIO",
    ),
    Target(
        "library.properties",
        (re.compile(r"(?m)(^version[ \t]*=[ \t]*)[^\r\n]*"),),
        "Arduino",
    ),
    Target(
        "idf_component.yml",
        (
            re.compile(r'(?m)(^version[ \t]*:[ \t]*")[^"\r\n]*(?=")'),
            re.compile(r"(?m)(^version[ \t]*:[ \t]*)[^\r\n#]*"),
        ),
        "ESP-IDF component manager",
    ),
    Target(
        "src/pyjet3d/__init__.py",
        (
            re.compile(
                r'(?s)(except PackageNotFoundError:\s*\n\s*return ")'
                r'[^"]*(?=")'
            ),
        ),
        "pyjet3d.__version__ fallback",
    ),
)


def read_version(root: Path) -> tuple[str, str]:
    """Return ``(tag, version)`` from ``version.txt``.

    ``tag`` keeps the leading ``v`` exactly as written (used for GitHub
    releases); ``version`` is the bare PEP 440 form used by package metadata.
    """

    path = root / VERSION_FILE
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SystemExit(f"error: {path} is missing") from None

    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(lines) != 1:
        raise SystemExit(
            f"error: {VERSION_FILE} must contain exactly one version line, "
            f"found {len(lines)}"
        )

    line = lines[0]
    match = VERSION_RE.match(line)
    if match is None:
        raise SystemExit(
            f"error: {VERSION_FILE} holds {line!r}; expected something like "
            f"'v0.3.2'"
        )

    version = match.group(1)
    tag = line if line.startswith("v") else "v" + version
    return tag, version


def sync(root: Path, *, check: bool, out: Callable[[str], None]) -> int:
    """Rewrite (or verify) every target. Returns 0 when all is well."""

    _tag, version = read_version(root)
    drifted: list[str] = []
    missing: list[str] = []

    for target in TARGETS:
        path = root / target.path
        if not path.is_file():
            # Every target is a tracked file; a missing one means the literal
            # cannot be verified at all, so this is an error rather than a skip.
            out(f"error: {target.path} is missing (expected {target.description})")
            missing.append(target.path)
            continue

        # newline="" keeps CRLF files byte-identical outside the version text.
        with path.open("r", encoding="utf-8", newline="") as handle:
            original = handle.read()

        match = target.find(original)
        if match is None:
            out(
                f"error: cannot locate the version literal in {target.path} "
                f"({target.description})"
            )
            missing.append(target.path)
            continue

        current = match.group(0)[len(match.group(1)) :]
        if current == version:
            continue

        drifted.append(target.path)
        if check:
            out(f"out of date: {target.path}: {current} (expected {version})")
            continue

        updated, count = target.patterns[0].subn(
            lambda m: m.group(1) + version, original, count=1
        )
        # Pattern 0 may not be the one that matched (unquoted fallbacks); fall
        # back to the matching pattern so only the matched literal changes.
        if count == 0:
            for pattern in target.patterns:
                candidate, count = pattern.subn(
                    lambda m: m.group(1) + version, original, count=1
                )
                if count:
                    updated = candidate
                    break
        if count == 0:
            out(f"error: {target.path} changed while syncing; re-run the script")
            return 2

        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(updated)
        out(f"updated: {target.path}: {current} -> {version}")

    if missing:
        out(
            f"error: {len(missing)} metadata file(s) could not be checked; "
            f"restore them and re-run the script"
        )
        return 2

    if check and drifted:
        out(
            f"error: {len(drifted)} file(s) disagree with {VERSION_FILE} "
            f"({version}). Run 'python scripts/sync_version.py' and commit the "
            f"result."
        )
        return 1

    if not drifted:
        out(f"{VERSION_FILE} ({version}) is in sync with all metadata files")
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Synchronise project versions with version.txt."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="report drift and exit non-zero instead of rewriting files",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="repository root to operate on (defaults to this checkout)",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    messages: list[str] = []
    status = sync(args.root.resolve(), check=args.check, out=messages.append)
    for message in messages:
        print(message)

    # Surface drift as file annotations when running in GitHub Actions.
    if args.check and status != 0 and os.environ.get("GITHUB_ACTIONS") == "true":
        for message in messages:
            if message.startswith("out of date: "):
                path = message.split(": ", 1)[1].split(":", 1)[0]
                print(
                    f"::error file={path},line=1::Version differs from "
                    f"{VERSION_FILE}; run python scripts/sync_version.py"
                )
    return status


if __name__ == "__main__":
    sys.exit(main())
