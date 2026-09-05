#!/usr/bin/env bash
# Verify that the active sandbox image can create, read, and precisely edit PPTX.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${SANDBOX_IMAGE:-skill-runtime:latest}"
PROBE_DIR="$(mktemp -d "$ROOT_DIR/.tmp-skill-runtime-ppt.XXXXXX")"
trap 'rm -rf "$PROBE_DIR"' EXIT

docker run --rm --network none \
  -v "$PROBE_DIR:/probe" \
  "$IMAGE" sh -lc '
set -eu
node <<'"'"'JS'"'"'
const PptxGenJS = require("pptxgenjs");

async function main() {
  const pptx = new PptxGenJS();
  pptx.layout = "LAYOUT_WIDE";
  pptx.author = "yxdp2 runtime probe";
  pptx.subject = "Synthetic non-clinical PPT runtime verification";

  const first = pptx.addSlide();
  first.background = { color: "EAF2FF" };
  first.addText("第一页保持不变", {
    x: 0.8, y: 1.2, w: 11.7, h: 0.8,
    fontFace: "Arial", fontSize: 30, bold: true, color: "173B67",
  });
  first.addText("KEEP-MARKER-7A91", {
    x: 0.8, y: 2.4, w: 6.0, h: 0.5,
    fontFace: "Arial", fontSize: 18, color: "2F6B9A",
  });

  const second = pptx.addSlide();
  second.background = { color: "E8F7F2" };
  second.addText("原第二页标题", {
    x: 0.8, y: 1.2, w: 11.7, h: 0.8,
    fontFace: "Arial", fontSize: 30, bold: true, color: "175B4D",
  });
  second.addText("EDIT-MARKER-4C27", {
    x: 0.8, y: 2.4, w: 6.0, h: 0.5,
    fontFace: "Arial", fontSize: 18, color: "27856F",
  });

  await pptx.writeFile({ fileName: "/probe/source.pptx" });
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
JS

python3 -m markitdown /probe/source.pptx > /probe/source.md

python3 <<'"'"'PY'"'"'
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

source = Path("/probe/source.pptx")
edited = Path("/probe/edited.pptx")
target = "ppt/slides/slide2.xml"
before = "原第二页标题".encode("utf-8")
after = "下一步".encode("utf-8")

with ZipFile(source, "r") as src, ZipFile(edited, "w", ZIP_DEFLATED) as dst:
    for item in src.infolist():
        payload = src.read(item.filename)
        if item.filename == target:
            if payload.count(before) != 1:
                raise SystemExit("expected exactly one editable slide title")
            payload = payload.replace(before, after)
        dst.writestr(item, payload)
PY

python3 -m markitdown /probe/edited.pptx > /probe/edited.md

python3 <<'"'"'PY'"'"'
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

source = Path("/probe/source.pptx")
edited = Path("/probe/edited.pptx")
source_text = Path("/probe/source.md").read_text(encoding="utf-8")
edited_text = Path("/probe/edited.md").read_text(encoding="utf-8")

def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()

def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())

with ZipFile(source) as left, ZipFile(edited) as right:
    first_before = left.read("ppt/slides/slide1.xml")
    first_after = right.read("ppt/slides/slide1.xml")
    second_before = left.read("ppt/slides/slide2.xml")
    second_after = right.read("ppt/slides/slide2.xml")

assert first_before == first_after
assert second_before != second_after
assert "KEEP-MARKER-7A91" in source_text and "KEEP-MARKER-7A91" in edited_text
assert "EDIT-MARKER-4C27" in source_text and "EDIT-MARKER-4C27" in edited_text
assert "原第二页标题" in source_text and "原第二页标题" not in edited_text
assert "下一步" in edited_text

print(json.dumps({
    "image": "skill-runtime:latest",
    "source_sha256": sha256_file(source),
    "edited_sha256": sha256_file(edited),
    "slide1_xml_sha256": sha256_bytes(first_before),
    "slide2_before_xml_sha256": sha256_bytes(second_before),
    "slide2_after_xml_sha256": sha256_bytes(second_after),
    "markitdown_read_ok": True,
    "pptxgenjs_create_ok": True,
    "xml_edit_ok": True,
}, ensure_ascii=False, sort_keys=True))
PY
'
