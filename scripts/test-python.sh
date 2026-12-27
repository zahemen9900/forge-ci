#!/usr/bin/env bash
# Each file uses its own temporary database, so files can run side by side.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
pids=()
i=0
for file in apps/*/tests/test_*.py packages/*/tests/test_*.py; do
  uv run --no-sync pytest -q -p no:cacheprovider --basetemp="$work/$i" "$@" "$file" > "$work/$i.log" 2>&1 &
  pids+=("$!")
  files[i]=$file
  i=$((i + 1))
done
failed=0
for n in "${!pids[@]}"; do
  code=0
  wait "${pids[n]}" || code=$?
  # Pytest returns 5 when a marker selects nothing in a file.
  if [ "$code" -ne 0 ] && [ "$code" -ne 5 ]; then
    failed=1
    cat "$work/$n.log"
  fi
  echo "${files[n]}: $(tail -n 1 "$work/$n.log")"
done
exit "$failed"
