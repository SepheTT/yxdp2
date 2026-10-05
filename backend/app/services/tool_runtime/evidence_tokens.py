from __future__ import annotations

import hashlib
from app.services.tool_runtime.kb_delivery import delivered_text
from dataclasses import dataclass
from typing import Any


PLATFORM_EVIDENCE_SOURCE_FIELDS = frozenset({
    "content",
    "source_type",
    "source",
    "doc_title",
    "page_no",
    "quote_text",
    "ref_id",
    "source_chunk_id",
    "retrieval_score",
})


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def quote_hash(quote_text: str) -> str:
    return _sha256_text(str(quote_text or ""))[:16]


@dataclass(frozen=True)
class EvidenceToken:
    token_id: str
    tool_name: str
    query: str
    result_index: int
    doc_title: str
    page_no: Any
    quote_text: str
    ref_id: str | None = None
    source_chunk_id: str | None = None
    retrieval_score: Any = None
    # Opaque handle of the host receipt for the same served passage, when the
    # calling runtime minted one (see HostReceiptRegistry). It is host-owned: it
    # is read off the host's own returned hit at mint time, never off model
    # output. It is what lets a *cited* token be projected as a knowledge source
    # without re-deriving document identity, so a token without it stays
    # unprojectable instead of half-identified.
    source_ref: str | None = None

    @property
    def quote_hash(self) -> str:
        return quote_hash(self.quote_text)

    def public_trace_item(self) -> dict[str, Any]:
        item = {
            "evidence_token_id": self.token_id,
            "tool_name": self.tool_name,
            "result_index": self.result_index,
            "doc_title": self.doc_title,
            "page_no": self.page_no,
            "quote_hash": self.quote_hash,
        }
        if self.source_chunk_id:
            item["source_chunk_id"] = self.source_chunk_id
        if self.ref_id:
            item["ref_id"] = self.ref_id
        if self.source_ref:
            item["source_ref"] = self.source_ref
        return item


def canonicalize_search_hit_to_token_payload(
    result: dict[str, Any],
    *,
    tool_name: str,
    query: str,
    result_index: int,
) -> dict[str, Any]:
    return {
        "tool_name": tool_name,
        "query": str(query or ""),
        "result_index": int(result_index),
        "doc_title": str(result.get("doc_title") or ""),
        "page_no": result.get("page_no"),
        "quote_text": delivered_text(result),
        "ref_id": str(result.get("ref_id") or "").strip() or None,
        "source_chunk_id": str(result.get("source_chunk_id") or "").strip() or None,
        "retrieval_score": result.get("score", result.get("retrieval_score")),
        # Host-attached on the returned hit by the caller's receipt minter; absent
        # for callers that mint no receipts.
        "source_ref": str(result.get("source_ref") or "").strip() or None,
    }


def expand_token_to_evidence_item(
    token: EvidenceToken,
    *,
    original_item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Expand a minted token into canonical output evidence.

    Non-source fields from the agent's token-only evidence item are preserved.
    Platform-owned source/provenance fields are overwritten by the ledger.
    """

    expanded = {
        key: value
        for key, value in (original_item or {}).items()
        if key not in PLATFORM_EVIDENCE_SOURCE_FIELDS
        and key not in {"evidence_token_id", "token_id"}
    }
    provenance = dict(expanded.get("provenance") or {}) if isinstance(expanded.get("provenance"), dict) else {}
    provenance = {
        key: value
        for key, value in provenance.items()
        if key not in PLATFORM_EVIDENCE_SOURCE_FIELDS
        and key not in {"evidence_token_id", "token_id"}
    }
    provenance.update({
        "channel": "tool_runtime_evidence_token",
        "evidence_token_id": token.token_id,
        "tool_name": token.tool_name,
    })
    expanded.update({
        "source_type": "platform_kb_token",
        "doc_title": token.doc_title,
        "page_no": token.page_no,
        "quote_text": token.quote_text,
        "provenance": provenance,
    })
    if token.source_chunk_id:
        expanded["source_chunk_id"] = token.source_chunk_id
    if token.ref_id:
        expanded["ref_id"] = token.ref_id
        provenance["ref_id"] = token.ref_id
    if token.retrieval_score is not None:
        expanded["retrieval_score"] = token.retrieval_score
    return expanded


class EvidenceTokenLedger:
    def __init__(self, *, run_id: str) -> None:
        self.run_id = str(run_id or "")
        self._tokens: dict[str, EvidenceToken] = {}
        self._sequence = 0

    def mint(
        self,
        *,
        tool_name: str,
        query: str,
        result_index: int,
        doc_title: str,
        page_no: Any,
        quote_text: str,
        ref_id: str | None = None,
        source_chunk_id: str | None = None,
        retrieval_score: Any = None,
        source_ref: str | None = None,
    ) -> EvidenceToken:
        self._sequence += 1
        seed = "|".join([
            self.run_id,
            str(self._sequence),
            str(tool_name or ""),
            str(query or ""),
            str(result_index),
            str(doc_title or ""),
            str(page_no or ""),
            quote_hash(quote_text),
        ])
        token = EvidenceToken(
            token_id=f"evtk_{_sha256_text(seed)[:20]}",
            tool_name=str(tool_name or ""),
            query=str(query or ""),
            result_index=int(result_index),
            doc_title=str(doc_title or ""),
            page_no=page_no,
            quote_text=str(quote_text or ""),
            ref_id=str(ref_id or "").strip() or None,
            source_chunk_id=str(source_chunk_id or "").strip() or None,
            retrieval_score=retrieval_score,
            source_ref=str(source_ref or "").strip() or None,
        )
        self._tokens[token.token_id] = token
        return token

    def mint_search_result(
        self,
        *,
        tool_name: str,
        query: str,
        result_index: int,
        result: dict[str, Any],
    ) -> EvidenceToken:
        payload = canonicalize_search_hit_to_token_payload(
            result,
            tool_name=tool_name,
            query=query,
            result_index=result_index,
        )
        return self.mint(**payload)

    def resolve(self, token_id: str) -> EvidenceToken | None:
        return self._tokens.get(str(token_id or "").strip())

    def __len__(self) -> int:
        return len(self._tokens)

    def public_trace_summary(self) -> dict[str, Any]:
        tokens = [token.public_trace_item() for token in self._tokens.values()]
        return {
            "minted_token_count": len(tokens),
            "tokens": tokens,
        }

    def restore_sequence(self, value: int) -> None:
        """Advance only the durable sequence cursor; token payloads stay DB-owned."""

        self._sequence = max(self._sequence, max(0, int(value)))

    def canonical_items(self) -> list[tuple[int, dict[str, Any]]]:
        """Return complete host-only payloads for the durable ledger adapter."""

        start = self._sequence - len(self._tokens)
        return [
            (
                start + index,
                {
                    "token_id": token.token_id,
                    "tool_name": token.tool_name,
                    "query": token.query,
                    "result_index": token.result_index,
                    "doc_title": token.doc_title,
                    "page_no": token.page_no,
                    "quote_text": token.quote_text,
                    "ref_id": token.ref_id,
                    "source_chunk_id": token.source_chunk_id,
                    "retrieval_score": token.retrieval_score,
                    "source_ref": token.source_ref,
                },
            )
            for index, token in enumerate(self._tokens.values(), start=1)
        ]
