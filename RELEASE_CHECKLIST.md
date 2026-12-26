# PyFulmen Release Checklist

Reference: `docs/publishing.md` for full details. This file captures the
high-level order of operations for each release.

1. **Bump version + docs**
   - `make version-set VERSION=X.Y.Z` (or `make version-bump-<type>`)
   - Update `CHANGELOG.md`, `RELEASE_NOTES.md`, and `docs/releases/vX.Y.Z.md`
   - Run `uv lock` and commit changes
2. **Run quality gates** – `make prepush`
3. **Build + verify artifacts** – `make release-verify`
4. **Twine metadata check** – `uv run twine check dist/pyfulmen-X.Y.Z-py3-none-any.whl dist/pyfulmen-X.Y.Z.tar.gz`
5. **Consolidated gate** – `make prepublish` (verifies `SHA256SUMS.txt` and records `.artifacts/prepublish.json`)
6. **Final release sanity** – `make release-check` (requires clean tree + sentinel)
7. **Signed tag + push (on fast-forwarded `main`)**
   - Export required Infosec signing identity env vars:
     - `PYFULMEN_GPG_HOMEDIR` (dedicated Infosec signing keyring)
     - `PYFULMEN_TAGGER_NAME` and `PYFULMEN_TAGGER_EMAIL` (fail-closed SSOT; `PYFULMEN_TAGGER_EMAIL` **must** be an email address verified on GitHub for the signing key so GitHub displays a Verified badge rather than `bad_email`)
     - `PYFULMEN_PGP_KEY_ID` (defaults to the Infosec signing subkey)
     - Optional: `PYFULMEN_MINISIGN_KEY` / `PYFULMEN_MINISIGN_PUB`
   - `make release-tag`
   - `make release-verify-tag`
   - `PYFULMEN_REQUIRE_TAG=1 make release-guard-tag-version`
   - `git push origin main && git push origin vX.Y.Z`
8. **Publish (from the tagged `main` commit)**
   - TestPyPI: `PYPI_TEST_TOKEN=… make release-publish-test`
   - PyPI: `PYPI_TOKEN=… make release-publish-prod` (enforces `PYFULMEN_REQUIRE_TAG=1` guard + `release-verify-tag` before upload)
   - GitHub Release: `gh release create vX.Y.Z --verify-tag --notes-file docs/releases/vX.Y.Z.md dist/pyfulmen-X.Y.Z-py3-none-any.whl dist/pyfulmen-X.Y.Z.tar.gz dist/SHA256SUMS.txt`
9. **Post-publish verification** – `make verify-published-package VERIFY_PUBLISH_VERSION=X.Y.Z`
10. **Announce + update consumers** – Publish release notes and update downstream consumers

Never skip `make prepublish`. If any step fails, fix the issue, re-run from the
failed command, and ensure the sentinel is regenerated so `make release-check`
passes for the target version.
