#!/usr/bin/env bash
set -euo pipefail

VERSION="${1:-}"
if [[ -z "$VERSION" ]]; then
  echo "Usage: scripts/build-release.sh vX.Y.Z" >&2
  exit 2
fi
if ! git rev-parse "$VERSION" >/dev/null 2>&1; then
  echo "Tag or commit not found: $VERSION" >&2
  exit 2
fi

ROOT="$(git rev-parse --show-toplevel)"
OUT="$ROOT/dist/releases"
NAME="grag-intelligence-$VERSION"
mkdir -p "$OUT"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

git -C "$ROOT" archive --format=tar "$VERSION" | tar -xf - -C "$TMP"
printf '%s\n' "$VERSION" > "$TMP/RELEASE_VERSION.txt"
tar -C "$TMP" -czf "$OUT/$NAME.tar.gz" .
(
  cd "$OUT"
  sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256"
)
echo "Created $OUT/$NAME.tar.gz"
echo "Checksum: $OUT/$NAME.tar.gz.sha256"
