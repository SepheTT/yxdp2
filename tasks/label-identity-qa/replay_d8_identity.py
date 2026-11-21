"""Run the D8 identity comparison in the read-only verification container."""
import argparse
import ast
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import uuid


def load_patch(path, name):
    fullname = "app.services." + name
    parent = importlib.import_module("app.services")
    spec = importlib.util.spec_from_file_location(fullname, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[fullname] = module
    spec.loader.exec_module(module)
    setattr(parent, name, module)
    assert Path(module.__file__).parent == Path("/tmp/d8-replay")
    print(json.dumps({"meta": "patch", "module": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}),
          flush=True)
    return module


def check_render(partitions, partition, doc_id):
    part = next((p for p in partition["parts"] if p["doc_id"] == doc_id), None)
    parsed, sources = {}, {}
    if part:
        assert not part.get("selection_only")
        sources["S1"] = {key: part[key] for key in ("doc_id", "parse_run_id", "projection_id", "file_sha256")}
        sources["S1"]["text"] = "合成原文，用于核对发布文案。"
        parsed[part["id"]] = {"body": "合成原文，用于核对发布文案。[S1]", "source_ids": ["S1"]}
    frozen = {"source_partitions": partition, "question": "合成原文发布核对"}
    answer = partitions.render(frozen, sources, set(sources), parsed)
    return {key: answer[key] for key in ("body", "completeness", "source_ids")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patch_dir", type=Path)
    args = parser.parse_args()
    assert "default_transaction_read_only=on" in os.environ["PGOPTIONS"]
    assert sys.dont_write_bytecode
    importlib.import_module("ro_guard")
    load_patch(args.patch_dir / "source_qa_identity_service.py", "source_qa_identity_service")
    partitions = load_patch(args.patch_dir / "source_qa_partitions.py", "source_qa_partitions")

    scanner_path = args.patch_dir / "a2_scan.py"
    tree = ast.parse(scanner_path.read_bytes(), filename=str(scanner_path))
    call = tree.body.pop()
    assert isinstance(call, ast.Expr) and isinstance(call.value, ast.Call) and call.value.func.id == "main"
    scanner = {"__name__": "d8_diagnosis"}
    original_argv = sys.argv
    try:
        sys.argv = [str(scanner_path)]
        exec(compile(tree, str(scanner_path), "exec"), scanner)
    finally:
        sys.argv = original_argv

    original_outcome = scanner["doc_outcome"]
    original_out = scanner["out"]
    examples = {}
    def outcome(doc_id, requirement, partition):
        record = original_outcome(doc_id, requirement, partition)
        partition = partition or {}
        own = [p for p in partition.get("parts", ()) if p["doc_id"] == doc_id]
        notices = list(dict.fromkeys(p["identity_notice"] for p in own if p.get("identity_notice")))
        record["identity_notice"] = notices
        record["blocked_sources"] = partition.get("blocked_sources", [])
        category = ("different" if record["status"] == "product_different" else
                    "missing" if "正文未识别出药名" in notices else
                    "match" if any(n.startswith("正文另出现") for n in notices) else
                    "near" if notices else None)
        if category and category not in examples and len(partition.get("parts", ())) == int(bool(own)):
            examples[category] = (doc_id, partition)
        return record

    def out(record):
        if record.get("scope") == "in_documents":
            record = {key: record[key] for key in ("doc_id", "title", "q_file", "q_prod", "readings_detail", "brand")}
        elif "meta" not in record:
            return
        original_out(record)

    scanner.update(doc_outcome=outcome, out=out)
    scanner["main"]()
    original_out({"meta": "render_examples", "examples": {
        category: {"doc_id": doc_id, **check_render(partitions, partition, doc_id)}
        for category, (doc_id, partition) in examples.items()}})

    from app.core.database import get_conn
    from app.services import source_qa_service
    question = "柴银颗粒的用法用量是什么？孕妇能不能用？"
    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        frozen = source_qa_service.accept_context(conn, session={"session_id": str(uuid.uuid4())},
            actor=scanner["ADMIN"], is_admin=True, question=question, scope={})
        partition = frozen["source_partitions"]
        part, = partition["parts"]
        assert part["title"] == "柴银颗粒-8g-鲁南厚普制药有限公司.pdf"
        assert "柴根颗粒" in part["identity_notice"]
        assert not partition["missing"]
        original_out({"meta": "exact_chaiyin", "partition": partition,
                      "render": check_render(partitions, partition, part["doc_id"])})
        conn.rollback()


if __name__ == "__main__":
    main()
