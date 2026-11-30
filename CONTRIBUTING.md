# Contributing to Jet

Contributions are welcome — bug reports, fixes, new platforms, new examples,
documentation improvements, all of it. Please open an issue or pull request
on the official repository.

## Contribution licensing

Jet is distributed under the [MIT License](LICENSE). By submitting a
contribution, you agree to make it available under the same licence.
No separate Contributor Licence Agreement is required.

You retain copyright in your contributions. Please only submit work that
you have the right to contribute under MIT, including any necessary
permission from your employer or other copyright holders. Preserve any
applicable third-party copyright and licence notices.

## Versioning

`version.txt` holds the current release version as a single line (`v0.3.2`) and
is the only file edited by hand when bumping it. Several build systems need a
plain copy of that version, so after changing `version.txt` run:

```bash
python scripts/sync_version.py
```

That rewrites `library.json`, `library.properties`, `idf_component.yml` and the
`pyjet3d.__version__` fallback in `src/pyjet3d/__init__.py`. CMake, `setup.py`
and `pyproject.toml` read `version.txt` directly and need no edit.

`python scripts/sync_version.py --check` verifies the copies without touching
anything; the `version-sync` workflow runs it on every pull request and commits
the result automatically for pushes to `main`. `python -m pytest` includes the
same check (`tests/test_version_sync.py`).
