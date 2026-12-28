# Release a version

Pushing a version tag tests that commit, publishes the package to PyPI and creates a GitHub release with the same file. A version on PyPI can never be replaced or reused, so every release needs a new number.

## Once, before the first release

1. On GitHub, open the repository's **Settings → Environments** and create `pypi`. Add yourself as a required reviewer, so every release waits for your approval, and allow only tags that match `v*`.
2. On [PyPI](https://pypi.org/manage/account/publishing/), sign in and add a pending publisher for GitHub with these values. No password or token is stored.

   | Field | Value |
   |---|---|
   | PyPI project name | `forge-ci` |
   | Owner | `zahemen9900` |
   | Repository name | `forge-ci` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

PyPI does not reserve the name until the first release, so publish soon after this step.

## Every release

1. Change `version` in `pyproject.toml`, run `uv lock` and merge both files into `main`. The first release already has its number, `0.1.0`.
2. Tag that commit and push the tag.

   ```sh
   git fetch origin
   git tag v0.1.0 origin/main
   git push origin v0.1.0
   ```

3. Approve the `pypi` step in the run on GitHub.

The release stops before publishing if the tag differs from the version, the commit is not on `main` or a check fails.

## Try the package first

`make build` builds the package, installs it in an empty environment and confirms that a VPS would get the same files. `forge setup` never downloads Forge CI for the VPS. It sends the files installed on your computer and stops if they were changed.
