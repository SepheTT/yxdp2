from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, distribution
from io import BytesIO
from pathlib import Path

RAPIDOCR_VERSION = "3.10.1"
ONNXRUNTIME_VERSION = "1.19.2"
MAX_PNG_BYTES = 16 * 1024 * 1024
MAX_PNG_PIXELS = 16_000_000
MAX_PNG_EDGE = 8192

# Chinese-capable ONNX models from the RapidOCR wheel. The expected hashes are
# from its default_models.yaml. The recognition model contains its dictionary.
MODELS = {
    "Det": (
        "PP-OCRv6_det_small.onnx",
        "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    ),
    "Cls": (
        "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    ),
    "Rec": (
        "PP-OCRv6_rec_small.onnx",
        "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    ),
}
ENGINE_VERSION = "; ".join(
    [
        f"RapidOCR {RAPIDOCR_VERSION}",
        f"ONNX Runtime {ONNXRUNTIME_VERSION} CPU",
        *(f"{name} sha256:{digest[:12]}" for name, digest in MODELS.values()),
    ]
)


class PageTextCandidateError(Exception):
    def __init__(self, reason: str, http_status: int = 200):
        super().__init__(reason)
        self.reason = reason
        self.http_status = http_status


def verified_model_params() -> dict[str, str]:
    try:
        rapidocr_package = distribution("rapidocr")
        ort_package = distribution("onnxruntime")
    except PackageNotFoundError as exc:
        raise PageTextCandidateError("engine_unavailable") from exc
    if rapidocr_package.version != RAPIDOCR_VERSION or ort_package.version != ONNXRUNTIME_VERSION:
        raise PageTextCandidateError("engine_unavailable")

    paths = {}
    for stage, (name, digest) in MODELS.items():
        path = Path(rapidocr_package.locate_file(f"rapidocr/models/{name}"))
        try:
            hasher = sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
            actual_digest = hasher.hexdigest()
        except OSError as exc:
            raise PageTextCandidateError("model_unavailable") from exc
        if actual_digest != digest:
            raise PageTextCandidateError("model_unavailable")
        paths[f"{stage}.model_path"] = str(path)
    return paths


@lru_cache(maxsize=1)
def _load_engine():
    model_params = verified_model_params()
    try:
        import cv2
        from rapidocr import RapidOCR

        cv2.setNumThreads(1)
        # An explicit path bypasses RapidOCR's default model download code.
        return RapidOCR(
            params={
                **model_params,
                "Global.log_level": "error",
                "EngineConfig.onnxruntime.intra_op_num_threads": 1,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            }
        )
    except Exception as exc:
        raise PageTextCandidateError("engine_unavailable") from exc


def _decode_png(png: bytes, red_channel: bool):
    try:
        from PIL import Image
    except ImportError as exc:
        raise PageTextCandidateError("engine_unavailable") from exc

    try:
        with Image.open(BytesIO(png), formats=("PNG",)) as image:
            width, height = image.size
            if max(width, height) > MAX_PNG_EDGE or width * height > MAX_PNG_PIXELS:
                raise PageTextCandidateError("image_too_large", 413)
            if getattr(image, "n_frames", 1) != 1:
                raise PageTextCandidateError("invalid_png", 400)
            if "A" in image.getbands() or "transparency" in image.info:
                rgb = Image.new("RGB", image.size, "white")
                rgba = image.convert("RGBA")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb = image.convert("RGB")
            return rgb.getchannel("R") if red_channel else rgb
    except Image.DecompressionBombError as exc:
        raise PageTextCandidateError("image_too_large", 413) from exc
    except (OSError, SyntaxError, ValueError) as exc:
        raise PageTextCandidateError("invalid_png", 400) from exc


def recognize_page_text(png: bytes, red_channel: bool, *, include_lines: bool = False) -> dict:
    with _decode_png(png, red_channel) as image:
        engine = _load_engine()
        try:
            result = engine(image)
            strings = getattr(result, "txts", None) or ()
            text = "\n".join(strings).strip()
            boxes = getattr(result, "boxes", None)
            width, height = image.size
            lines = []
            if include_lines and boxes is not None and len(strings) == len(boxes):
                for string, quad in zip(strings, boxes):
                    if not string or len(quad) != 4:
                        continue
                    xs, ys = zip(*quad)
                    lines.append({"text": string, "bbox": [
                        max(0, float(min(xs)) * 1000 / width),
                        max(0, float(min(ys)) * 1000 / height),
                        min(1000, float(max(xs)) * 1000 / width),
                        min(1000, float(max(ys)) * 1000 / height),
                    ]})
        except Exception as exc:
            raise PageTextCandidateError("engine_failed") from exc
    if not text:
        raise PageTextCandidateError("no_text")
    receipt = {"status": "complete", "text": text, "engine_version": ENGINE_VERSION}
    if include_lines:
        receipt["lines"] = lines
    return receipt
