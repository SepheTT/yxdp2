#!/usr/bin/env python3
"""Import pending drafts or operate an owner-authorized server review batch.

No command runs without --execute. Import authenticates through the existing API;
server commands require direct deployment DB access, never a supplied --user-id.
A review package must be reviewed externally. This script does not call a model.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Explicitly perform the selected action; default only validates arguments.",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    imp = sub.add_parser("import", help="Authenticated API import; always pending, never confirms or applies.")
    imp.add_argument("--base-url", required=True, help="Existing API base, e.g. http://127.0.0.1:8000/api/v1")
    imp.add_argument("--manifest", type=Path, required=True)
    imp.add_argument(
        "--token-stdin",
        action="store_true",
        required=True,
        help="Read the existing session credential from stdin, never a file.",
    )
    package = sub.add_parser(
        "review-package", help="Trusted deployment command: freeze server-rendered PNGs for an existing authorization."
    )
    package.add_argument("--authorization-id", required=True)
    package.add_argument("--output", type=Path, required=True)
    confirm = sub.add_parser(
        "confirm-proxy", help="Trusted deployment command: verify a reviewed decision manifest; does not apply."
    )
    confirm.add_argument("--authorization-id", required=True)
    confirm.add_argument("--review-run-id", required=True)
    confirm.add_argument("--decisions", type=Path, required=True)
    confirm.add_argument("--review-report", type=Path, required=True)
    apply = sub.add_parser(
        "apply", help="Trusted deployment command: apply the authorization owner's confirmed items per document."
    )
    apply.add_argument("--authorization-id", required=True)
    args = parser.parse_args()
    if not args.execute:
        print(
            json.dumps(
                {
                    "executed": False,
                    "action": args.action,
                    "message": "Pass --execute to perform this action. No library was accessed.",
                }
            )
        )
        return 0
    if args.action == "import":
        # The server owns strict schema validation and derives the importing identity.
        token = sys.stdin.readline().strip()
        if not token:
            parser.error("existing authenticated session credential required on stdin")
        payload = json.loads(args.manifest.read_text(encoding="utf-8"))
        request = Request(
            args.base_url.rstrip("/") + "/library/text-supplements/import",
            data=json.dumps(payload, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
            method="POST",
        )
        with urlopen(request, timeout=120) as response:
            result = json.load(response)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    # This is an operations entry, not an authorization-ID authentication route.
    # Direct DB credentials and OS deployment account access form its trust boundary.
    if not os.environ.get("PG_DSN"):
        parser.error("server mode requires an explicit PG_DSN from deployment environment")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    import psycopg
    from psycopg.rows import dict_row
    from app.services import text_supplement_service as service

    executed_by = f"{getpass.getuser()}:{os.getuid()}"
    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        auth, user = service.proxy_authorization(conn, args.authorization_id, for_apply=args.action == "apply")
        if args.action == "review-package":
            result = service.create_review_package(conn, args.authorization_id, executed_by=executed_by)
            args.output.mkdir(parents=True, exist_ok=False)
            for item in result["items"]:
                png = base64.b64decode(item.pop("png_base64"))
                path = args.output / (item["page_image"]["render_id"] + ".png")
                path.write_bytes(png)
                item["page_image"]["local_png"] = path.name
            (args.output / "review-package.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(
                json.dumps(
                    {
                        "review_run_id": result["review_run_id"],
                        "package_hash": result["package_hash"],
                        "items": len(result["items"]),
                        "output": str(args.output),
                    },
                    ensure_ascii=False,
                )
            )
        elif args.action == "confirm-proxy":
            decisions = json.loads(args.decisions.read_text(encoding="utf-8"))
            report_hash = hashlib.sha256(args.review_report.read_bytes()).hexdigest()
            result = service.confirm_proxy(
                conn,
                args.authorization_id,
                args.review_run_id,
                decisions["items"],
                report_sha256=report_hash,
                executed_by=executed_by,
            )
            print(json.dumps({"results": result}, ensure_ascii=False))
        elif args.action == "apply":
            # Each document commits separately; one failure does not cancel other PDFs.
            grouped = {}
            for item in auth["items"]:
                grouped.setdefault(item["doc_id"], []).append(item)
            results = []
            for doc_id, items in grouped.items():
                try:
                    row = service.document(conn, doc_id, user, write=True, lock=True)
                    listing = service.list_document(conn, row, user, limit=0)
                    allowed = {(x["draft_id"], x["revision"]) for x in items}
                    confirmed = [
                        {"draft_id": d["draft_id"], "revision": d["revision"]}
                        for d in listing["items"]
                        if d["can_apply"] and (d["draft_id"], d["revision"]) in allowed
                    ]
                    if not confirmed:
                        results.append(
                            {"doc_id": doc_id, "status": "unconfirmed", "counts": listing["summary"]["counts"]}
                        )
                        conn.commit()
                        continue
                    result = service.apply_confirmed(
                        conn, row, user, confirmed, service.pair(row), args.authorization_id + ":" + doc_id
                    )
                    conn.commit()
                    results.append({"doc_id": doc_id, **result})
                except service.SupplementError as exc:
                    conn.rollback()
                    results.append({"doc_id": doc_id, "status": "error", **exc.detail})
            print(json.dumps({"results": results}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
