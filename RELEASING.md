# Releasing

Releases go to PyPI from GitHub Actions (`.github/workflows/release.yml`) with Trusted Publishing: PyPI trusts this
repository's workflow through OIDC, so there is no API token or secret anywhere.

## One-time setup (owner)

1. Sign in at https://pypi.org, open **Your account > Publishing**
   (https://pypi.org/manage/account/publishing/), and fill in **Add a new pending publisher**, tab **GitHub**:

   | Field | Enter |
   |:--|:--|
   | PyPI Project Name | `mollusk` |
   | Owner | `molluskinc` |
   | Repository name | `mollusk-python` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

   Then **Add**. The project `mollusk` is created on PyPI by the first successful publish.

2. The GitHub environment `pypi` already exists in this repository (Settings > Environments). Optionally add
   yourself as a required reviewer there, so every publish waits for your approval.

3. Make the repository public before the first release: the PyPI page links to it (Source, Changelog), and
   those links do not open for others while it is private.

## Each release

1. Set the version in `src/mollusk/_version.py` and move the `CHANGELOG.md` entry from "unreleased" to the date.
   Merge to `main` with CI green.
2. On GitHub, **Releases > Draft a new release**, tag `vX.Y.Z` (must equal the version in `_version.py`, or the
   workflow stops), target `main`, and **Publish release**.
3. The **Release** workflow runs the tests, builds the sdist and wheel, and publishes them to
   https://pypi.org/p/mollusk.

A version can be published only once; to fix a bad release, publish a new version.
