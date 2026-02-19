from __future__ import annotations

import hashlib
import json
import urllib.request
from functools import lru_cache
from typing import Any, Dict, List, Optional, Type

from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.llm.prompt_loader import load_prompt


def _chat_completions_url(base: str) -> str:
    normalized = base.rstrip("/")
    if normalized.endswith("/chat/completions"):
        return normalized
    if normalized.endswith("/v1"):
        return f"{normalized}/chat/completions"
    return f"{normalized}/v1/chat/completions"


def _extract_reasoning_details(message: Dict[str, Any]) -> List[str]:
    items = message.get("reasoning_details")
    if not items:
        return []

    details: List[str] = []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    details.append(text.strip())
            elif isinstance(item, str) and item.strip():
                details.append(item.strip())
    elif isinstance(items, str) and items.strip():
        details.append(items.strip())

    return details


class LLMClient:
    def __init__(self) -> None:
        self.settings = get_settings()

    def call_structured(
        self,
        *,
        task_name: str,
        context: Dict[str, Any],
        output_model: Type[BaseModel],
        allowed_tools: Optional[List[str]] = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        allowed_tools = allowed_tools or []
        system_prompt = load_prompt("system", "base")
        task_prompt = load_prompt("tasks", task_name)
        template_prompt = load_prompt("templates", "json_output")

        prompt_bundle = {
            "system": system_prompt,
            "task": task_prompt,
            "template": template_prompt,
            "context": context,
            "allowed_tools": allowed_tools,
        }
        prompt_hash = hashlib.sha256(json.dumps(prompt_bundle, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

        raw: Dict[str, Any]
        tool_calls: List[dict[str, Any]] = []
        reasoning_details: List[str] = []

        if not self.settings.llm_enabled or self.settings.llm_mock_mode or not self.settings.llm_api_key:
            raw = self._mock_response(task_name, context)
            tool_calls = [{"name": tool, "source": "mock"} for tool in allowed_tools]
        else:
            raw, tool_calls, reasoning_details = self._remote_response(
                task_name=task_name,
                context=context,
                system_prompt=system_prompt,
                task_prompt=task_prompt,
                template_prompt=template_prompt,
                allowed_tools=allowed_tools,
            )

        try:
            parsed = output_model.model_validate(raw).model_dump()
        except ValidationError:
            fallback = self._mock_response(task_name, context)
            parsed = output_model.model_validate(fallback).model_dump()
            tool_calls.append({"name": "schema_fallback", "source": "local"})

        meta = {
            "task": task_name,
            "model_name": self.settings.llm_model_name,
            "model_version": self.settings.default_model_version,
            "prompt_hash": prompt_hash,
            "tool_calls": tool_calls,
            "allowed_tools": allowed_tools,
            "reasoning_details": reasoning_details,
        }
        return parsed, meta

    def _remote_response(
        self,
        *,
        task_name: str,
        context: Dict[str, Any],
        system_prompt: str,
        task_prompt: str,
        template_prompt: str,
        allowed_tools: List[str],
    ) -> tuple[dict[str, Any], List[dict[str, Any]], List[str]]:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": tool,
                    "description": f"Internal tool: {tool}",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
            for tool in allowed_tools
        ]

        payload: Dict[str, Any] = {
            "model": self.settings.llm_model_name,
            "messages": [
                {
                    "role": "system",
                    "content": "\n\n".join([item for item in [system_prompt, task_prompt, template_prompt] if item]),
                },
                {"role": "user", "content": json.dumps({"task": task_name, "context": context}, ensure_ascii=False)},
            ],
            "temperature": self.settings.llm_temperature,
            "top_p": self.settings.llm_top_p,
            "max_tokens": self.settings.llm_max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self.settings.llm_reasoning_split:
            payload["extra_body"] = {"reasoning_split": True}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        req = urllib.request.Request(
            url=_chat_completions_url(self.settings.llm_api_base),
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.settings.llm_api_key}",
            },
            method="POST",
        )

        with urllib.request.urlopen(req, timeout=self.settings.llm_timeout_seconds) as resp:
            body = json.loads(resp.read().decode("utf-8"))

        message = body.get("choices", [{}])[0].get("message", {})
        content = message.get("content")
        parsed: Dict[str, Any] = {}
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError:
                parsed = {"overall_summary": content, "overall_risk_level": "medium"}

        tool_calls: List[dict[str, Any]] = []
        for call in message.get("tool_calls", []) or []:
            tool_calls.append(
                {
                    "name": call.get("function", {}).get("name", "unknown"),
                    "source": "remote",
                }
            )

        reasoning_details = _extract_reasoning_details(message)
        return parsed, tool_calls, reasoning_details

    def _mock_response(self, task_name: str, context: Dict[str, Any]) -> Dict[str, Any]:
        if task_name == "extract_patient_facts":
            patient_ctx = context.get("patient_context", {})
            parsed_text = context.get("parsed_text", "")
            manual_notes = patient_ctx.get("manual_notes")
            chief = patient_ctx.get("chief_complaint")
            missing: List[str] = []
            if not manual_notes:
                missing.append("manual_notes")
            if not chief:
                missing.append("chief_complaint")
            return {
                "manual_notes": manual_notes,
                "chief_complaint": chief,
                "known_allergies": patient_ctx.get("known_allergies"),
                "comorbidities": patient_ctx.get("comorbidities", []),
                "text_length": len(parsed_text),
                "missing_fields": missing,
            }

        if task_name == "rerank_evidence":
            candidates = context.get("candidates", [])
            selected = [item.get("chunk_id") for item in candidates[:2] if item.get("chunk_id")]
            return {
                "selected_chunk_ids": selected,
                "rationale": "Top chunks selected by lexical-semantic merge in mock mode.",
            }

        if task_name == "generate_report":
            findings = context.get("findings", [])
            blocked = bool(context.get("blocked", False))
            if blocked:
                return {
                    "overall_summary": "检测到无证据结论，报告被阻断。",
                    "overall_risk_level": "high",
                }
            if not findings:
                return {
                    "overall_summary": "未发现明确规则命中，建议人工复核。",
                    "overall_risk_level": "low",
                }
            return {
                "overall_summary": f"已生成 {len(findings)} 条结构化结论并完成证据绑定。",
                "overall_risk_level": "medium",
            }

        if task_name == "compile_skill":
            return {
                "compiled_at": "llm-mock",
                "intent": context.get("clinical_intent"),
                "rules": context.get("rule_templates", []),
                "risk_mapping": context.get("risk_mapping_rules", []),
            }

        return {}


@lru_cache(maxsize=1)
def get_llm_client() -> LLMClient:
    return LLMClient()
