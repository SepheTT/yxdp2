"""Replay both identity policies on exported materials. No DB or model I/O."""
from __future__ import annotations

import argparse
import collections
from contextlib import ExitStack
from functools import lru_cache
import json
from pathlib import Path
import re
from unittest.mock import patch

from app.services import agent_composable_delivery_service as delivery
from app.services.document_identity_extractor import clean_product
from app.services.source_qa_identity_evidence import (
    STRICT_FIELDS, bilingual_file_label, complete_identity_windows, fact, numbered_table_caption,
    original_fields, original_identity_windows, verified_table_columns,
)
from app.services.source_qa_identity_service import Resolver, _STRENGTH, comparable, exact_strength, title_key


def read(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


class MaterialEvidence:
    def __init__(self, cards, aliases, originals, published, documents):
        self.advisory = collections.defaultdict(lambda: collections.defaultdict(list))
        self.names = collections.defaultdict(lambda: collections.defaultdict(list))
        self.originals = collections.defaultdict(lambda: collections.defaultdict(list))
        self.file_aliases = collections.defaultdict(list)
        self.titles = {d["source_document_id"]: d["document_title"] for d in documents}
        self.material_types = {card["doc_id"]: card["doc_type"] for card in cards}
        self.strength_headings = collections.defaultdict(dict)
        self.strength_lines = collections.defaultdict(list)
        self.versions = {}
        self.table_captions = collections.defaultdict(list)
        for card in cards:
            for key in ("card_product", "draft_product"):
                for field, value in (card.get(key) or {}).items():
                    if value and value != "[REDACTED]":
                        self.advisory[card["doc_id"]][field].append(fact(value, "export_" + key))
        for rows, source in ((aliases, "active_alias_rows"), (originals, "active_original_windows")):
            for row in rows:
                self.add(row["doc_id"], row["chunk_text"],
                         {"chunk_id": row["chunk_id"], "page_no": row["page_no"], "export": source})
        for export in published:
            for citation, source in (export.get("sources") or {}).items():
                if source.get("did") and source.get("x"):
                    self.add(source["did"], source["x"], {"turn_id": export["turn_id"],
                        "citation": citation, "page_no": source.get("p"), "export": "signed_source_text"},
                        section=source.get("sec"))
        for doc_id, items in self.strength_lines.items():
            drafts = [part for entry in self.advisory[doc_id]["specifications"] for part in entry["value"]]
            for value, loc, text in items:
                heading = self.strength_headings[doc_id].get(str(loc["page_no"]))
                if heading and any(exact_strength(value[0], candidate) for candidate in drafts):
                    # Export lacks physical order. Require an isolated value,
                    # a same-page heading and an agreeing snapshot field.
                    self._record(doc_id, "specifications", value, loc, text, heading=heading)

    def bind_original_versions(self, path, documents):
        if not path.exists():
            return
        by_id = {d["source_document_id"]: d for d in documents}
        with path.open() as stream:
            for line in stream:
                entry = json.loads(line)
                doc_id = entry["doc_id"]
                doc = by_id.get(doc_id)
                if entry["version_origin"] != "active" or not doc:
                    continue
                row = entry["document"]
                row = {**row, "doc_id": doc_id}
                if row.get("file_sha256") != doc.get("source_file_sha256"):
                    continue
                doc.update(parse_run_id=entry["parse_run_id"], retrieval_projection_id=entry["projection_id"])
                if row["doc_type"] != "drug_label":
                    continue
                chunks = [{**c, "chunk_id": c["kb_chunk_id"], "source_ref": c["source_ref_json"],
                           "text": c["evidence_text"]} for c in entry["chunks"]]
                exact = collections.defaultdict(list)
                for field, item in original_identity_windows(row, chunks):
                    exact[field].append(item)
                self.versions[doc_id] = (row, chunks)
                for field, item in complete_identity_windows(row, chunks):
                    exact[field].append(item)
                for field in STRICT_FIELDS:
                    self.originals[doc_id][field] = exact[field]
                # The exact active projection supersedes approximate or clipped name reads.
                self.names[doc_id]["generic_name"] = self.originals[doc_id]["generic_name"] = exact["generic_name"]
                if exact["specifications"]:
                    self.originals[doc_id]["specifications"] = exact["specifications"]

    def matching_table_documents(self, doc_ids, columns):
        return [d for d in doc_ids if d in self.versions and verified_table_columns(*self.versions[d], columns)]

    def matching_numbered_table_documents(self, doc_ids, section, number):
        return [d for d in doc_ids if any(numbered_table_caption(text, section, number)
                                           for text in self.table_captions.get(d, ()))]

    def add(self, doc_id, text, anchor, *, section=None):
        if anchor.get("chunk_id"):
            self.table_captions[doc_id].extend(line for line in text.splitlines() if line.startswith("表题"))
        if alias := bilingual_file_label(text, self.titles.get(doc_id, "")):
            self.file_aliases[doc_id].append(fact(alias[0], "material_file_label", anchor=[anchor], original=text))
        for field, value, start, end in original_fields(text, strict=False):
            self._record(doc_id, field, value, anchor, text[start:end])
        if anchor.get("chunk_id"):
            if re.fullmatch(r"[【\[]规\s*格[】\]]", text.strip()):
                self.strength_headings[doc_id][str(anchor["page_no"])] = anchor
            elif _STRENGTH.fullmatch(comparable(text).rstrip("。.")):
                if strength := clean_product("specifications", text.strip().rstrip("。.")):
                    self.strength_lines[doc_id].append((strength, anchor, text))
        # The historical signed source binds this explicit label to its own
        # section. This export still lacks the live projection/hash receipt.
        if section and len(section) == 1:
            names = {"生产企业": "manufacturer", "受托生产企业": "manufacturer",
                     "上市许可持有人": "marketing_authorization_holder", "规格": "specifications"}
            field = names.get(section[0])
            if field and ("企业名称" in text or "持有人名称" in text or field == "specifications"):
                raw = text.removeprefix("持有人名称：").removeprefix("持有人名称:")
                value = clean_product(field, raw)
                if value:
                    self._record(doc_id, field, value, anchor, text)

    def _record(self, doc_id, field, value, anchor, original, *, heading=None):
        items = self.originals[doc_id][field]
        if any(item["value"] == value and item["original"] == original for item in items):
            return
        item = fact(value, "material_original", anchor=[anchor, heading] if heading else [anchor], original=original)
        items.append(item)
        if field in {"generic_name", "brand_name"}:
            self.names[doc_id][field].append(item)

    def fields(self, doc_ids, required):
        return {d: {field: self.originals.get(d, {}).get(field, ()) for field in required} for d in doc_ids}


def load(root):
    evidence = root / "evidence"
    docs = read(evidence / "docs_ctx.json")
    aliases = read(evidence / "alias_chunks.json")
    originals = read(evidence / "pc_chunks.json")
    for name in ("calib_chunks_all.json", "extra_chunks.json"):
        if (additional := evidence / name).exists():
            originals.extend(read(additional))
    detail = read(evidence / "detail_all.json")
    cards_path = evidence / "idcards_all.json"
    turns_path = evidence / "turns.json"
    turns = read(turns_path if turns_path.exists() else root / "turns.json")
    return docs, aliases, originals, detail, read(cards_path) if cards_path.exists() else [], turns


def brief(requirement, docs, *, legacy=False, aliases=None):
    refs = []
    for ref in requirement["source_references"]:
        reasons = dict(ref)
        if legacy:
            text = delivery._title(ref.get("text", "").strip("《》"))
            stem, qualifiers = delivery._qualifiers(text)
            reasons["fields"] = [
                {"field": "product_or_title", "requested": stem, "source": "legacy_file_title_or_rewritten_alias"},
                *({"field": "untyped_title_qualifier", "requested": q, "source": "legacy_title_substring"}
                  for q in qualifiers),
            ]
            reasons["target_title_evidence"] = [
                {"doc_id": d, "title": docs[d]["document_title"], "rewritten_aliases": aliases.get(d, [])}
                for d in ref.get("retained_document_ids", [])
            ]
        refs.append(reasons)
    reasons = requirement.get("clarification_reason")
    if legacy and requirement["needs_clarification"]:
        reasons = ("ambiguous_title" if requirement.get("ambiguous_titles") else
                   "unmatched_title" if requirement.get("unmatched_titles") else "selected_scope_or_antecedent")
    return {
        "target_ids": requirement["target_document_ids"], "clarify": requirement["needs_clarification"],
        "clarification_reason": reasons, "unmatched_titles": requirement.get("unmatched_titles", []),
        "ambiguous_titles": requirement.get("ambiguous_titles", []),
        "candidates": requirement.get("title_candidates", []), "fields": refs,
        "bindings": requirement.get("source_identity_bindings", []),
        "gaps": requirement.get("source_identity_gaps", []),
        "quantities": requirement.get("source_identity_quantities", {}),
    }


def historical_sources(turn, detail, answer, title_ids):
    src_ids = set()
    ambiguous = []
    available = detail.get("sources") or {}
    public = answer.get("sources") or {}
    citations = answer.get("source_ids") or turn.get("srcs") or []
    for citation in citations:
        source = available.get(citation, {})
        if source.get("did"):
            src_ids.add(source["did"])
            continue
        title = public.get(citation, {}).get("title")
        if title:
            matched = title_ids.get(title_key(title), [])
            if len(matched) == 1:
                src_ids.update(matched)
            else:
                ambiguous.append({"title": title, "candidate_ids": matched})
    return sorted(src_ids), [dict(title=t, candidate_ids=ds) for t, ds in {
        x["title"]: x["candidate_ids"] for x in ambiguous}.items()]


def exported_history_and_answers(root, turns):
    messages = read(root / "evidence/messages.json")
    answers_by_id = {}
    answers_by_question = {}
    sessions = collections.defaultdict(list)
    for message in messages:
        source = (message.get("artifact_json") or {}).get("source_qa")
        if source and source.get("turn_id"):
            answers_by_id[source["turn_id"]] = source
        if message.get("message_type") == "text" and message.get("role") in {"user", "assistant"}:
            sessions[message["session_id"]].append(message)
    result = {}
    for items in sessions.values():
        items.sort(key=lambda m: m["seq"])
        user_seq = None
        for message in items:
            if message["role"] == "user":
                user_seq = message["seq"]
            elif user_seq is not None:
                source = (message.get("artifact_json") or {}).get("source_qa")
                if source:
                    answers_by_question[message["session_id"], user_seq] = source
    for turn in turns:
        history = [{"role": m["role"], "content": m.get("content") or ""}
            for m in sessions[turn["session"]] if m["seq"] < turn["seq"]]
        result[turn["session"], turn["seq"]] = history
    return result, answers_by_id, answers_by_question


def behavior_difference(old, new):
    return [name for name, differs in (
        ("target_ids", set(old["target_ids"]) != set(new["target_ids"])),
        ("clarify", old["clarify"] != new["clarify"]),
        ("clarification_details", old["clarify"] and new["clarify"] and
         (set(old["unmatched_titles"]) != set(new["unmatched_titles"])
          or set(old["ambiguous_titles"]) != set(new["ambiguous_titles"])
          or {c["document_id"] for c in old["candidates"]} != {c["document_id"] for c in new["candidates"]})),
        ("named_partial_gap", bool(new["gaps"] and not new["clarify"])),
        ("partitioned_publication", bool(not new["clarify"]
            and (len(new["target_ids"]) > 1 or new["gaps"]
                 or any(b.get("navigation_only") for b in new["bindings"])))),
    ) if differs]


class CachedRegex:
    """The old path compiles several thousand repeated title patterns per turn."""

    def __getattr__(self, name):
        return getattr(re, name)

    @staticmethod
    @lru_cache(maxsize=32768)
    def compile(pattern, flags=0):
        return re.compile(pattern, flags)

    def finditer(self, pattern, string, flags=0):
        return self.compile(pattern, flags).finditer(string)

    @lru_cache(maxsize=8192)
    def split(self, pattern, string, maxsplit=0, flags=0):
        return tuple(self.compile(pattern, flags).split(string, maxsplit))


class CachedMakerWord:
    def __init__(self, pattern):
        self.pattern = pattern

    @lru_cache(maxsize=8192)
    def search(self, text):
        return self.pattern.search(text)

    def finditer(self, text):
        return self.pattern.finditer(text)


def replay(root):
    # Cache pure normalization and compiled patterns in the offline process.
    # The legacy policy and input remain identical to the original tool.
    with ExitStack() as stack:
        stack.enter_context(patch.object(delivery, "re", CachedRegex()))
        stack.enter_context(patch.object(delivery, "_MAKER_WORD", CachedMakerWord(delivery._MAKER_WORD)))
        for key in ("_title", "_title_subject", "_segment", "_product", "_without_form", "_qualifiers"):
            stack.enter_context(patch.object(delivery, key, lru_cache(maxsize=32768)(getattr(delivery, key))))
        yield from replay_with_legacy_policy(root)


def replay_with_legacy_policy(root):
    docs, aliases, originals, detail, cards, turns = load(root)
    mapping = {d["source_document_id"]: d for d in docs}
    by_detail = {d["turn_id"]: d for d in detail}
    evidence = MaterialEvidence(cards, aliases, originals, detail, docs)
    evidence.bind_original_versions(root / "evidence/delivery/document-versions.jsonl", docs)
    resolver = Resolver(docs, evidence)
    with patch("app.core.database.fetch_all", return_value=aliases):
        old_aliases, old_labels = delivery.label_title_aliases(None, docs)
    aliases_by_doc = collections.defaultdict(list)
    for alias, ids in old_aliases.items():
        for doc_id in ids:
            aliases_by_doc[doc_id].append(alias)
    histories, answers_by_id, answers_by_question = exported_history_and_answers(root, turns)
    recent = {}
    for turn in turns:
        key = (turn["session"], turn["seq"])
        exported_id = turn.get("turn_id")
        answer = answers_by_id.get(exported_id) or answers_by_question.get(key) or {}
        if answer.get("question", "").strip() != turn["q"].strip() and answer.get("turn_id") != exported_id:
            answer = {}
        turn_id = exported_id or answer.get("turn_id")
        run = by_detail.get(turn_id, {})
        scope = answer.get("scope") or {}
        explicit_ids = sorted(set(scope.get("doc_ids") or turn.get("ref") or []))
        # Keep an explicitly selected but unexported document out of the pool.
        # A count alone cannot reconstruct a subset, even when it says one.
        limited = explicit_ids or None
        in_scope = [d for d in docs if limited is None or d["source_document_id"] in limited]
        history = histories[key]
        common = dict(selected_document_ids=limited, selected_source_classes=True)
        old_result = delivery.freeze_delivery_requirement(turn["q"], docs, history,
            **common, title_aliases=old_aliases, label_document_ids=old_labels)
        applicable = turn.get("mode") == "source_qa"
        preceding_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), None)
        preceding = recent.get(turn["session"], ("", {}))
        antecedent = preceding[1] if preceding_user == preceding[0] else {}
        anaphora = delivery.source_qa_antecedent_requested(turn["q"])
        new_result = delivery.freeze_delivery_requirement(turn["q"], docs, history,
            **common, source_identity_resolver=resolver,
            **({"previous_source_identity": antecedent}
               if anaphora else {})) if applicable else old_result
        prior_ids = {b["doc_id"] for b in antecedent.get("source_identity_bindings", ())
                     if not b.get("navigation_only")}
        current_scope_test = {}
        if applicable and anaphora and limited and prior_ids - set(limited):
            current_scope_test = delivery.freeze_delivery_requirement(turn["q"], docs, history,
                selected_source_classes=True, source_identity_resolver=resolver,
                previous_source_identity=antecedent)
        recent[turn["session"]] = (turn["q"], new_result if applicable else {})
        old = brief(old_result, mapping, legacy=True, aliases=aliases_by_doc)
        new = brief(new_result, mapping) if applicable else old
        src_ids, ambiguous = historical_sources(turn, run, answer, resolver.titles)
        yield {
            "session": turn["session"], "seq": turn["seq"], "turn_id": turn_id,
            "mode": turn["mode"], "evidence_level": "材料级回放",
            "missing_exact_inputs": ["frozen_readable_scope_and_versions", "per_turn_identity_snapshot"],
            "applied_selected_ids": limited, "selected_ids_outside_export": sorted(set(explicit_ids) - mapping.keys()),
            "assumed_scope_size": len(in_scope), "historical_scope_count": run.get("doc_count"),
            "detail_joined": bool(run), "has_read_trace": any(t.get("reads") for t in run.get("traces") or []),
            "historical_cited_document_ids": src_ids, "historical_unmapped_source_titles": ambiguous,
            "new_policy_applies": applicable, "old": old, "new": new,
            **({"current_readable_scope_diagnostic": brief(current_scope_test, mapping)}
               if current_scope_test else {}),
            "behavior_changes": behavior_difference(old, new) if applicable else [],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export_root", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="write one JSON object per exported turn")
    args = parser.parse_args()
    workspace = Path(__file__).resolve().parents[2]
    if not Path(delivery.__file__).resolve().is_relative_to(workspace / "backend"):
        parser.error("PYTHONPATH must select this worktree's backend")
    if args.output.resolve().is_relative_to(args.export_root.resolve()):
        parser.error("output must be outside the read-only export")
    summary = collections.Counter()
    with args.output.open("w", encoding="utf-8") as stream:
        for item in replay(args.export_root):
            print(json.dumps(item, ensure_ascii=False, separators=(",", ":")), file=stream)
            summary[item["evidence_level"]] += 1
            summary["changed"] += bool(item["behavior_changes"])
            summary["detail_joined"] += item["detail_joined"]
            summary["read_trace"] += item["has_read_trace"]
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
