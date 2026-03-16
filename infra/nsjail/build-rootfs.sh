#!/bin/bash
# Build nsjail rootfs from Docker image.
# Must run on Linux (includes nsjail smoke test).
# Outputs: skill-runtime-$VERSION.tar.gz + .sha256
set -euo pipefail

IMAGE="${1:-skill-runtime:latest}"
OUTPUT_DIR="${2:-.}"
NSJAIL_CFG="${NSJAIL_CFG:-$(dirname "$0")/skill-sandbox.cfg}"

DIGEST=$(docker inspect --format '{{.Id}}' "$IMAGE")
VERSION=$(echo "$DIGEST" | cut -c8-19)
TARGET="$OUTPUT_DIR/skill-runtime-$VERSION"

echo "Building rootfs from $IMAGE → $TARGET (digest: $VERSION)"

# Export image filesystem
CID=$(docker create "$IMAGE")
CLEANUP="docker rm $CID 2>/dev/null"
trap "$CLEANUP" EXIT
mkdir -p "$TARGET"
docker export "$CID" | tar -C "$TARGET" -xf -

# Manifest (for audit, non-blocking)
docker run --rm "$IMAGE" python3 --version > "$TARGET/.rootfs_manifest" 2>&1
docker run --rm "$IMAGE" node --version >> "$TARGET/.rootfs_manifest" 2>&1
echo "source=$IMAGE digest=$DIGEST build=$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$TARGET/.rootfs_manifest"

# Smoke test — mount candidate $TARGET directly (not symlink)
echo "Smoke testing..."
SMOKE_DIR=$(mktemp -d /tmp/nsjail-smoke-XXXXXX)
mkdir -p "$SMOKE_DIR"/{work,output,input,skill}
CLEANUP="$CLEANUP; rm -rf $SMOKE_DIR"
trap "$CLEANUP" EXIT

nsjail --config "$NSJAIL_CFG" \
  --bindmount_ro "$TARGET:/" \
  --bindmount_ro "$SMOKE_DIR/input:/input" \
  --bindmount_ro "$SMOKE_DIR/skill:/skill" \
  --bindmount "$SMOKE_DIR/work:/work" \
  --bindmount "$SMOKE_DIR/output:/output" \
  -- python3 -c "import duckdb,pandas,openpyxl; print('python ok')" \
  || { echo "Python smoke FAILED"; rm -rf "$TARGET"; exit 1; }

nsjail --config "$NSJAIL_CFG" \
  --bindmount_ro "$TARGET:/" \
  --bindmount_ro "$SMOKE_DIR/input:/input" \
  --bindmount_ro "$SMOKE_DIR/skill:/skill" \
  --bindmount "$SMOKE_DIR/work:/work" \
  --bindmount "$SMOKE_DIR/output:/output" \
  -- node -e "console.log('node ok')" \
  || { echo "Node smoke FAILED"; rm -rf "$TARGET"; exit 1; }

# Package + checksum (cd ensures .sha256 has basename only, portable)
tar czf "$OUTPUT_DIR/skill-runtime-$VERSION.tar.gz" -C "$OUTPUT_DIR" "skill-runtime-$VERSION"
(cd "$OUTPUT_DIR" && sha256sum "skill-runtime-$VERSION.tar.gz" > "skill-runtime-$VERSION.tar.gz.sha256")
rm -rf "$TARGET"

echo "Done."
echo "Artifact: $OUTPUT_DIR/skill-runtime-$VERSION.tar.gz"
echo "Checksum: $(cat "$OUTPUT_DIR/skill-runtime-$VERSION.tar.gz.sha256")"
