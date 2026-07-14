from __future__ import annotations

import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.services.document_grounded_chat_service import set_document_message_feedback
from app.services.knowledge_item_service import utc_now_iso
from backend.tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


class DocumentChatMessageFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        set_up_temp_pg_schema(cls, prefix="test_document_chat_feedback")

    @classmethod
    def tearDownClass(cls) -> None:
        tear_down_temp_pg_schema(cls)

    def setUp(self) -> None:
        now = utc_now_iso()
        artifact = json.dumps(
            {
                "document_grounded_answer": {
                    "answer_status": "covered_by_approved_knowledge",
                    "knowledge_citations": [],
                    "raw_block_matches": [],
                }
            }
        )
        with get_conn() as conn:
            execute(
                conn,
                "INSERT INTO chat_sessions(session_id,title,user_id,status,created_at,updated_at) VALUES('session-1','doc','doctor-1','active',%s,%s)",
                (now, now),
            )
            execute(
                conn,
                "INSERT INTO chat_messages(message_id,session_id,seq,role,message_type,content,created_at) VALUES('user-1','session-1',1,'user','text','question',%s)",
                (now,),
            )
            execute(
                conn,
                "INSERT INTO chat_messages(message_id,session_id,seq,role,message_type,content,artifact_json,created_at) VALUES('assistant-1','session-1',2,'assistant','text','answer',%s,%s)",
                (artifact, now),
            )
            conn.commit()

    def tearDown(self) -> None:
        with get_conn() as conn:
            for table in (
                "document_chat_message_feedback",
                "document_distillation_remediation_cases",
                "chat_messages",
                "chat_sessions",
            ):
                execute(conn, f"DELETE FROM {table}")
            conn.commit()

    def test_feedback_is_message_scoped_reversible_and_preserves_case_audit(self) -> None:
        context = {"run_id": "run-1", "collection_id": "collection-1"}
        with get_conn() as conn:
            up = set_document_message_feedback(
                conn,
                context=context,
                session_id="session-1",
                message_id="assistant-1",
                reaction="up",
                case_type=None,
                note="",
                reported_by="doctor-1",
            )
            self.assertEqual("up", up["reaction"])
            repeated = set_document_message_feedback(
                conn,
                context=context,
                session_id="session-1",
                message_id="assistant-1",
                reaction="up",
                case_type=None,
                note="",
                reported_by="doctor-1",
            )
            self.assertEqual(up["feedback_id"], repeated["feedback_id"])

            first_down = set_document_message_feedback(
                conn,
                context=context,
                session_id="session-1",
                message_id="assistant-1",
                reaction="down",
                case_type="citation_mismatch",
                note="first issue",
                reported_by="doctor-1",
            )
            first_case_id = first_down["remediation_case_id"]
            changed = set_document_message_feedback(
                conn,
                context=context,
                session_id="session-1",
                message_id="assistant-1",
                reaction="down",
                case_type="missing_knowledge",
                note="changed issue",
                reported_by="doctor-1",
            )
            self.assertNotEqual(first_case_id, changed["remediation_case_id"])
            self.assertEqual("dismissed", fetch_one(conn, "SELECT status FROM document_distillation_remediation_cases WHERE case_id=%s", (first_case_id,))["status"])

            cancelled = set_document_message_feedback(
                conn,
                context=context,
                session_id="session-1",
                message_id="assistant-1",
                reaction="none",
                case_type=None,
                note="",
                reported_by="doctor-1",
            )
            self.assertEqual("cancelled", cancelled["status"])
            self.assertIsNone(cancelled["reaction"])
            self.assertEqual(
                "dismissed",
                fetch_one(
                    conn,
                    "SELECT status FROM document_distillation_remediation_cases WHERE case_id=%s",
                    (changed["remediation_case_id"],),
                )["status"],
            )
            self.assertEqual(2, len(fetch_all(conn, "SELECT case_id FROM document_distillation_remediation_cases")))
            self.assertEqual(1, len(fetch_all(conn, "SELECT feedback_id FROM document_chat_message_feedback")))
            repeated_cancel = set_document_message_feedback(
                conn,
                context=context,
                session_id="session-1",
                message_id="assistant-1",
                reaction="none",
                case_type=None,
                note="",
                reported_by="doctor-1",
            )
            self.assertEqual(cancelled["updated_at"], repeated_cancel["updated_at"])
            conn.rollback()

    def test_concurrent_first_down_creates_one_remediation_case(self) -> None:
        context = {"run_id": "run-1", "collection_id": "collection-1"}
        barrier = threading.Barrier(4)

        def submit() -> dict[str, object]:
            with get_conn() as conn:
                barrier.wait(timeout=5)
                result = set_document_message_feedback(
                    conn,
                    context=context,
                    session_id="session-1",
                    message_id="assistant-1",
                    reaction="down",
                    case_type="citation_mismatch",
                    note="same concurrent report",
                    reported_by="doctor-1",
                )
                conn.commit()
                return result

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: submit(), range(4)))

        self.assertEqual(1, len({str(result["remediation_case_id"]) for result in results}))
        with get_conn() as conn:
            self.assertEqual(1, len(fetch_all(conn, "SELECT case_id FROM document_distillation_remediation_cases")))
            self.assertEqual(1, len(fetch_all(conn, "SELECT feedback_id FROM document_chat_message_feedback")))


if __name__ == "__main__":
    unittest.main()
