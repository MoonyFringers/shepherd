Release process
================

Prerequisites
--------------

- **git-cliff**, for changelog generation: binary download (recommended,
  see the [GitHub Releases page](https://github.com/orhun/git-cliff/releases)),
  `pip install git-cliff`, `cargo install git-cliff`, or
  `npm install -g git-cliff`.
- Write access to `MoonyFringers/shepherd` to push tags.

Automated path
---------------

From the repo root:

```sh
./scripts/release.sh <version>   # e.g. ./scripts/release.sh 1.2.0
```

This updates `src/version`, regenerates `CHANGELOG.md` via `git-cliff`
(config: `cliff.toml`), commits
`chore(release): prepare release <version>`, and creates the annotated
tag `v<version>`.

Verify before pushing:

```sh
git show HEAD
```

Check `src/version` has the right number and `CHANGELOG.md`'s new
section looks correct.

Publish:

```sh
git push origin main refs/tags/v1.2.0
```

Pushing the `v`-prefixed tag triggers `.github/workflows/release.yaml`.
Verify the Linux tarball attached to the draft prerelease, then publish
the draft on GitHub.

Manual fallback
-----------------

If the script fails:

```sh
# 1. Set src/version to 1.2.0 (without the tag prefix).

# 2. Generate the changelog entry.
git cliff --tag v1.2.0 --output CHANGELOG.md

# 3. Commit.
git add src/version CHANGELOG.md
git commit -m "chore(release): prepare release 1.2.0"

# 4. Tag.
git tag -a v1.2.0 -m "Release v1.2.0"

# 5. Push.
git push origin main refs/tags/v1.2.0
```

Verify the attached tarball and publish the draft as in the automated path.

See also
--------

`docs/release-process.md` is the fuller reference this workflow
distills; keep both in sync if the script or CI trigger changes.
