from __future__ import annotations

import argparse
import json
import os
import sys

from app.core.config import get_settings
from app.retrieval.reranker import assert_reranker_ready, get_reranker_status


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check the selected local or remote BGE reranker path.")
    parser.add_argument(
        "--load-model",
        action="store_true",
        help="Probe the selected scorer; remote mode sends one synthetic pair.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON instead of a compact text summary.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()
    status = get_reranker_status(load_model=False)
    status.update(
        {
            "evidence_rerank_strategy": getattr(settings, "evidence_rerank_strategy", ""),
            "evidence_rerank_llm_fallback_enabled": bool(
                getattr(settings, "evidence_rerank_llm_fallback_enabled", False)
            ),
            "hf_home": os.environ.get("HF_HOME", ""),
            "hf_hub_offline": os.environ.get("HF_HUB_OFFLINE", ""),
            "transformers_offline": os.environ.get("TRANSFORMERS_OFFLINE", ""),
        }
    )

    try:
        status = assert_reranker_ready(load_model=args.load_model)
        status.update(
            {
                "evidence_rerank_strategy": getattr(settings, "evidence_rerank_strategy", ""),
                "evidence_rerank_llm_fallback_enabled": bool(
                    getattr(settings, "evidence_rerank_llm_fallback_enabled", False)
                ),
                "hf_home": os.environ.get("HF_HOME", ""),
                "hf_hub_offline": os.environ.get("HF_HUB_OFFLINE", ""),
                "transformers_offline": os.environ.get("TRANSFORMERS_OFFLINE", ""),
            }
        )
    except Exception as exc:  # noqa: BLE001
        status["ready"] = False
        status["error"] = f"{type(exc).__name__}: {exc}"
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
        else:
            print(f"reranker_ready=false error={status['error']}", file=sys.stderr)
            print(
                "package_available={package_available} model={model_name} local_path_exists={model_path_exists}".format(
                    **status
                ),
                file=sys.stderr,
            )
        return 1

    status["ready"] = True
    if args.json:
        print(json.dumps(status, ensure_ascii=False, indent=2))
    else:
        print(
            "reranker_ready=true enabled={enabled} loaded={loaded} model={model_name} "
            "strategy={evidence_rerank_strategy} llm_fallback={evidence_rerank_llm_fallback_enabled} "
            "use_fp16={use_fp16}".format(
                **status
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
