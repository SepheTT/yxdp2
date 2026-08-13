from __future__ import annotations

from collections.abc import Iterator, Sequence
import json
from typing import Any

from app.llm.registry_runtime import assistant_content, post_chat_completion_with_receipt


class PlatformLangExtractModel:
    """Factory wrapper that avoids importing the optional runtime at module load."""

    @staticmethod
    def _validate_envelope(content: str) -> str:
        """Validate the stable raw envelope before LangExtract resolves it.

        The platform adapter owns the registry call and therefore cannot rely
        on LangExtract's provider-specific schema hooks.  The provider still
        receives JSON mode, while this boundary enforces the minimum envelope
        needed by the resolver.  Invalid output fails closed at the source-unit
        level; it is never handed to evidence verification as a candidate.
        """
        try:
            payload = json.loads(content)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("grounded_extraction_response_json_invalid") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("extractions"), list):
            raise RuntimeError("grounded_extraction_response_schema_invalid")
        return content

    @staticmethod
    def create(
        *,
        task_name: str,
        source_context: dict[str, Any],
        max_model_calls: int,
        timeout_seconds: int,
    ) -> Any:
        from langextract.core import base_model, data, types

        class _RegistryLanguageModel(base_model.BaseLanguageModel):
            format_type = data.FormatType.JSON

            def __init__(self) -> None:
                super().__init__()
                self.receipts: list[dict[str, Any]] = []
                self.model_calls = 0

            def infer(
                self,
                batch_prompts: Sequence[str],
                **kwargs: Any,
            ) -> Iterator[Sequence[types.ScoredOutput]]:
                del kwargs
                for prompt in batch_prompts:
                    if self.model_calls >= max_model_calls:
                        raise RuntimeError("grounded_extraction_model_call_budget_exceeded")
                    response, receipt = post_chat_completion_with_receipt(
                        task_name=task_name,
                        source_context=source_context,
                        messages=[{"role": "user", "content": prompt}],
                        temperature=0.0,
                        max_tokens=3000,
                        response_format={"type": "json_object"},
                        timeout=float(timeout_seconds),
                        max_attempts=1,
                    )
                    self.model_calls += 1
                    self.receipts.append(
                        {
                            "logical_call_id": receipt.logical_call_id,
                            "audit_call_id": receipt.audit_call_id,
                            "provider_id": receipt.provider_id,
                            "model_id": receipt.model_id,
                            "model_name": receipt.model_name,
                            "config_version": receipt.config_version,
                            "request_hash": receipt.request_hash,
                        }
                    )
                    content = PlatformLangExtractModel._validate_envelope(assistant_content(response))
                    yield [types.ScoredOutput(score=1.0, output=content)]

        return _RegistryLanguageModel()
