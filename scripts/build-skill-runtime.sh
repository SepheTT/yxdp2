#!/bin/bash
# Build skill-runtime:latest from default package lists.
#
# This is the manual bootstrap path for building the sandbox runtime image
# when the managed build service (sandbox_build_service) is not available.
#
# Usage:
#   ./scripts/build-skill-runtime.sh
#
# Prerequisites:
#   - Docker daemon running
#   - Python 3.9+ on PATH (for reading default package lists)
set -euo pipefail
cd "$(dirname "$0")/.."

TMPDIR=$(mktemp -d)
trap "rm -rf $TMPDIR" EXIT

echo "Generating package lists from defaults..."
python3 -c "
import sys; sys.path.insert(0, 'backend')
from app.services.sandbox_package_metadata import DEFAULT_PYTHON_PACKAGES, DEFAULT_NPM_PACKAGES
with open('$TMPDIR/sandbox-requirements.txt', 'w') as f:
    if DEFAULT_PYTHON_PACKAGES:
        f.write('\n'.join(DEFAULT_PYTHON_PACKAGES) + '\n')
with open('$TMPDIR/sandbox-npm-packages.txt', 'w') as f:
    if DEFAULT_NPM_PACKAGES:
        f.write('\n'.join(DEFAULT_NPM_PACKAGES) + '\n')
print(f'  Python: {len(DEFAULT_PYTHON_PACKAGES)} packages')
print(f'  npm:    {len(DEFAULT_NPM_PACKAGES)} packages')
"

cp backend/Dockerfile.sandbox "$TMPDIR/"
echo "Building skill-runtime:latest..."
if [[ -n "${SKILL_RUNTIME_PLATFORM:-}" ]]; then
  docker build --platform "$SKILL_RUNTIME_PLATFORM" \
    -f "$TMPDIR/Dockerfile.sandbox" -t skill-runtime:latest "$TMPDIR"
else
  docker build -f "$TMPDIR/Dockerfile.sandbox" \
    -t skill-runtime:latest "$TMPDIR"
fi
echo ""
echo "Done: skill-runtime:latest"
echo "Verify: docker run --rm skill-runtime:latest sh -lc 'node -e \"require(\\\"pptxgenjs\\\")\" && python3 -m markitdown --help >/dev/null'"
