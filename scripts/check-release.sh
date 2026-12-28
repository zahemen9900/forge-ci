#!/usr/bin/env bash
# A version on PyPI can never be replaced, so check the tag before anything is published.
set -euo pipefail
cd "$(dirname "$0")/.."
tag=${1:?Usage: check-release.sh v1.2.3}
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)
[ "$tag" = "v$version" ] || { echo "The tag is $tag, but pyproject.toml says $version." >&2; exit 1; }
git merge-base --is-ancestor HEAD origin/main || { echo "Tag a commit that is on main." >&2; exit 1; }
echo "Ready to release $version."
