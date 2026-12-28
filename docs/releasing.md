# Release a version

Pushing a version tag tests that commit, publishes the package to PyPI and creates a GitHub release with the same file. A version on PyPI can never be replaced or reused, so every release needs a new number.

## Once, before the first release

1. On GitHub, open the repository's **Settings → Environments** and create `pypi`. Under **Deployment branches and tags**, allow only tags that match `v*`. To confirm each release by hand, also add yourself as a required reviewer.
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

1. Change `version` in `pyproject.toml`, run `uv lock` and merge both files into `main`.
2. Tag that commit and push the tag. This publishes the version as soon as the checks pass, with no further question.

   ```sh
   git fetch origin
   git tag v1.2.3 origin/main
   git push origin v1.2.3
   ```

The release stops before publishing if the tag differs from the version, the commit is not on `main` or a check fails. To stop it yourself, cancel the run on GitHub before the checks finish.

## Try the package first

`make build` builds the package, installs it in an empty environment and confirms that a VPS would get the same files. `forge setup` never downloads Forge CI for the VPS. It sends the files installed on your computer and stops if they were changed.
