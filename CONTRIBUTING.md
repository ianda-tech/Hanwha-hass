# Contributing

## Versions

This project uses semantic versions, `MAJOR.MINOR.PATCH`.

- Git tags are `vX.Y.Z`, for example `v2.0.0`.
- `custom_components/hanwha_vision/manifest.json` uses the same numbers without the leading `v`.
- The first `## [X.Y.Z]` heading in [CHANGELOG.md](CHANGELOG.md) is that same version. Continuous integration fails when the two differ.

When to bump which number:

- **Patch** (`2.0.1`). A fix that does not change how an existing config entry or entity is set up.
- **Minor** (`2.1.0`). A new capability that keeps existing config entries and entity ids working.
- **Major** (`3.0.0`). A change that breaks an existing config entry, renames entity ids people already use, or requires the integration to be set up again.

`2.0.0` is the first tagged release. It is the version that includes Wisenet Wave. The `0.x` manifest numbers were development builds and were not tagged.

Do not create the tag or the GitHub release by hand. When commits that change the manifest version land on `main`, the Release workflow reads each matching changelog section and publishes a GitHub release. If one push contains more than one version, each version is tagged on the commit that introduced it. HACS offers those releases to people who install the integration.

## Tests

```bash
python -m pip install -r requirements_test.txt
python scripts/check_version.py
python -m pytest
```
