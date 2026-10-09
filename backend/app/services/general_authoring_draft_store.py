from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

from app.core.config import get_settings
from app.core.general_authoring_limits import AUTHORING_MAX_MESSAGE_CHARS

logger = logging.getLogger(__name__)

AUTHORING_DRAFT_TTL_SECONDS = 24 * 60 * 60
AUTHORING_APPLY_LEASE_SECONDS = 120
AUTHORING_SESSION_TTL_SECONDS = 24 * 60 * 60
AUTHORING_MAX_TURNS = 20


class DraftStoreUnavailable(RuntimeError):
    pass


class DraftNotFound(ValueError):
    pass


class DraftAccessDenied(ValueError):
    pass


class DraftConflict(ValueError):
    pass


def _brief_guard(check, *args):
    try:
        return check(*args)
    except ValueError as exc:
        raise DraftConflict(str(exc)) from exc


def _now_ms() -> int:
    return int(time.time() * 1000)


def _loads(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        value = json.loads(str(raw))
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _dumps(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _editor_url_for(object_type: str, skill_id: str, version_id: str) -> str:
    """Single source for the post-Apply deep link (see general_authoring_service)."""
    from app.services.general_authoring_service import _editor_url

    return _editor_url(object_type, skill_id, version_id)


class GeneralAuthoringDraftStore:
    """Owner-scoped Redis store for transient authoring state.

    No prompt or secret is logged.  All updates that depend on a prior state or
    revision use WATCH/MULTI so concurrent tabs cannot silently overwrite each
    other.
    """

    def __init__(self, client: Any | None = None) -> None:
        self._client = client

    def _redis(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import redis

            self._client = redis.Redis.from_url(
                get_settings().redis_url,
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=2.0,
            )
            return self._client
        except Exception as exc:  # noqa: BLE001
            raise DraftStoreUnavailable("draft_store_unavailable") from exc

    @staticmethod
    def request_key(user_id: str, request_id: str) -> str:
        return f"yxdp2:general-authoring:request:{user_id}:{request_id}"

    @staticmethod
    def draft_key(draft_id: str) -> str:
        return f"yxdp2:general-authoring:draft:{draft_id}"

    def ping(self) -> None:
        try:
            self._redis().ping()
        except Exception as exc:  # noqa: BLE001
            raise DraftStoreUnavailable("draft_store_unavailable") from exc

    def _read(self, key: str) -> dict[str, Any] | None:
        try:
            return _loads(self._redis().get(key))
        except Exception as exc:  # noqa: BLE001
            raise DraftStoreUnavailable("draft_store_unavailable") from exc

    def create_request(self, *, user_id: str, request_id: str, object_type: str) -> dict[str, Any]:
        key = self.request_key(user_id, request_id)
        payload = {
            "request_id": request_id,
            "owner_user_id": user_id,
            "object_type": object_type,
            "state": "generating",
            "draft_id": None,
            "reason_code": None,
            "updated_at": _now_ms(),
        }
        try:
            created = self._redis().set(key, _dumps(payload), ex=AUTHORING_DRAFT_TTL_SECONDS, nx=True)
        except Exception as exc:  # noqa: BLE001
            raise DraftStoreUnavailable("draft_store_unavailable") from exc
        if not created:
            existing = self._read(key)
            if existing is None:
                raise DraftConflict("request_conflict")
            if str(existing.get("object_type") or "") != object_type:
                raise DraftConflict("request_object_type_conflict")
            return existing
        return payload

    def get_request(self, *, user_id: str, request_id: str) -> dict[str, Any]:
        payload = self._read(self.request_key(user_id, request_id))
        if payload is None:
            raise DraftNotFound("request_not_found")
        return payload

    def _watch_update(
        self,
        *,
        key: str,
        mutate: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        client = self._redis()
        try:
            from redis.exceptions import WatchError
        except Exception:  # pragma: no cover - redis dependency is required in production
            WatchError = RuntimeError  # type: ignore[assignment,misc]
        for _ in range(4):
            try:
                with client.pipeline() as pipe:
                    pipe.watch(key)
                    current = _loads(pipe.get(key))
                    if current is None:
                        raise DraftNotFound("draft_not_found")
                    updated = mutate(dict(current))
                    updated["updated_at"] = _now_ms()
                    pipe.multi()
                    pipe.set(key, _dumps(updated), ex=AUTHORING_DRAFT_TTL_SECONDS)
                    pipe.execute()
                    return updated
            except (DraftNotFound, DraftAccessDenied, DraftConflict):
                raise
            except WatchError:
                continue
            except Exception as exc:  # noqa: BLE001
                raise DraftStoreUnavailable("draft_store_unavailable") from exc
        raise DraftConflict("concurrent_update")

    def complete_request(
        self,
        *,
        user_id: str,
        request_id: str,
        draft: dict[str, Any],
    ) -> dict[str, Any]:
        request_key = self.request_key(user_id, request_id)
        draft_key = self.draft_key(str(draft["draft_id"]))
        client = self._redis()
        try:
            from redis.exceptions import WatchError
        except Exception:  # pragma: no cover
            WatchError = RuntimeError  # type: ignore[assignment,misc]
        for _ in range(4):
            try:
                with client.pipeline() as pipe:
                    pipe.watch(request_key, draft_key)
                    request = _loads(pipe.get(request_key))
                    if request is None:
                        raise DraftNotFound("request_not_found")
                    if request.get("state") != "generating":
                        raise DraftConflict(str(request.get("state") or "request_not_generating"))
                    if pipe.get(draft_key) is not None:
                        raise DraftConflict("draft_id_conflict")
                    now = _now_ms()
                    stored_draft = {
                        **draft,
                        "owner_user_id": user_id,
                        "state": "generated",
                        "revision": 1,
                        "created_at": now,
                        "updated_at": now,
                    }
                    stored_request = {
                        **request,
                        "state": "generated",
                        "draft_id": draft["draft_id"],
                        "reason_code": None,
                        "updated_at": now,
                    }
                    pipe.multi()
                    pipe.set(draft_key, _dumps(stored_draft), ex=AUTHORING_DRAFT_TTL_SECONDS)
                    pipe.set(request_key, _dumps(stored_request), ex=AUTHORING_DRAFT_TTL_SECONDS)
                    pipe.execute()
                    return stored_draft
            except (DraftNotFound, DraftAccessDenied, DraftConflict):
                raise
            except WatchError:
                continue
            except Exception as exc:  # noqa: BLE001
                raise DraftStoreUnavailable("draft_store_unavailable") from exc
        raise DraftConflict("concurrent_update")

    def fail_request(self, *, user_id: str, request_id: str, reason_code: str,
                     assistant_text: str | None = None, turn_type: str | None = None) -> dict[str, Any]:
        key = self.request_key(user_id, request_id)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("state") == "cancelled":
                return current
            if current.get("state") != "generating":
                raise DraftConflict("request_not_generating")
            current.update({"state": "failed", "reason_code": reason_code})
            if assistant_text is not None:
                current.update(assistant_text=assistant_text, turn_type=turn_type)
                current.pop("draft_id", None)
            return current

        return self._watch_update(key=key, mutate=mutate)

    def cancel_request(self, *, user_id: str, request_id: str) -> dict[str, Any]:
        key = self.request_key(user_id, request_id)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("state") in {"cancelled", "failed"}:
                return current
            if current.get("state") != "generating":
                raise DraftConflict("request_not_cancellable")
            current.update({"state": "cancelled", "reason_code": "cancelled_by_user"})
            return current

        return self._watch_update(key=key, mutate=mutate)

    def get_draft(self, *, user_id: str, draft_id: str) -> dict[str, Any]:
        payload = self._read(self.draft_key(draft_id))
        if payload is None:
            raise DraftNotFound("draft_not_found")
        if str(payload.get("owner_user_id") or "") != user_id:
            raise DraftAccessDenied("draft_access_denied")
        return payload

    def update_draft(
        self,
        *,
        user_id: str,
        draft_id: str,
        revision: int,
        patch: dict[str, Any],
    ) -> dict[str, Any]:
        key = self.draft_key(draft_id)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("owner_user_id") != user_id:
                raise DraftAccessDenied("draft_access_denied")
            if current.get("state") != "generated":
                raise DraftConflict("draft_not_editable")
            if int(current.get("revision") or 0) != revision:
                raise DraftConflict("revision_conflict")
            current.update(patch)
            current["revision"] = revision + 1
            return current

        return self._watch_update(key=key, mutate=mutate)

    def discard_draft(self, *, user_id: str, draft_id: str, revision: int) -> dict[str, Any]:
        key = self.draft_key(draft_id)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("owner_user_id") != user_id:
                raise DraftAccessDenied("draft_access_denied")
            if int(current.get("revision") or 0) != revision:
                raise DraftConflict("revision_conflict")
            if current.get("state") == "discarded":
                return current
            if current.get("state") != "generated":
                raise DraftConflict("draft_not_discardable")
            current["state"] = "discarded"
            current["revision"] = revision + 1
            return current

        return self._watch_update(key=key, mutate=mutate)

    def acquire_apply(self, *, user_id: str, draft_id: str, revision: int) -> dict[str, Any]:
        key = self.draft_key(draft_id)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("owner_user_id") != user_id:
                raise DraftAccessDenied("draft_access_denied")
            if int(current.get("revision") or 0) != revision:
                raise DraftConflict("revision_conflict")
            state = str(current.get("state") or "")
            lease_expires = int(current.get("apply_lease_expires_at") or 0)
            if state == "applying" and lease_expires > _now_ms():
                raise DraftConflict("apply_in_progress")
            if state not in {"generated", "failed", "applying"}:
                raise DraftConflict("draft_not_applicable")
            current["state"] = "applying"
            current["apply_lease_expires_at"] = _now_ms() + AUTHORING_APPLY_LEASE_SECONDS * 1000
            current["revision"] = revision + 1
            current["reason_code"] = None
            return current

        return self._watch_update(key=key, mutate=mutate)

    def finish_apply(
        self,
        *,
        user_id: str,
        draft_id: str,
        skill_id: str,
        version_id: str,
        editor_kind: str,
        editor_url: str,
    ) -> dict[str, Any]:
        key = self.draft_key(draft_id)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("owner_user_id") != user_id:
                raise DraftAccessDenied("draft_access_denied")
            if current.get("state") not in {"applying", "applied_unpublished"}:
                raise DraftConflict("draft_not_applying")
            current.update({
                "state": "applied_unpublished",
                "skill_id": skill_id,
                "version_id": version_id,
                "skill_version_id": version_id,
                # Same contract as the session Apply: the link must resolve to the
                # exact Version, otherwise the editor opens the published row.
                "editor_kind": editor_kind,
                "editor_url": editor_url,
                "apply_lease_expires_at": None,
                "reason_code": None,
            })
            return current

        return self._watch_update(key=key, mutate=mutate)

    def fail_apply(self, *, user_id: str, draft_id: str, reason_code: str) -> dict[str, Any]:
        key = self.draft_key(draft_id)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("owner_user_id") != user_id:
                raise DraftAccessDenied("draft_access_denied")
            if current.get("state") != "applying":
                return current
            current.update({
                "state": "generated",
                "reason_code": reason_code,
                "apply_lease_expires_at": None,
            })
            return current

        return self._watch_update(key=key, mutate=mutate)

    # ------------------------------------------------------------------
    # general_authoring_session_v2
    #
    # One store owns every transient authoring write.  Chat turns, manual
    # candidate submits (right column / canvas), undo and apply all go through
    # the same WATCH/MULTI revision commit, so no surface can hold a second
    # private copy of the draft.
    # ------------------------------------------------------------------

    @staticmethod
    def session_key(session_id: str) -> str:
        return f"yxdp2:general-authoring:session:{session_id}"

    @staticmethod
    def session_request_key(user_id: str, request_id: str) -> str:
        return f"yxdp2:general-authoring:session-request:{user_id}:{request_id}"

    def create_session(self, *, user_id: str, request_id: str, session: dict[str, Any]) -> dict[str, Any]:
        """Create a session, or return the existing one for a repeated request_id."""
        request_key = self.session_request_key(user_id, request_id)
        session_id = str(session["session_id"])
        client = self._redis()
        try:
            created = client.set(request_key, session_id, ex=AUTHORING_SESSION_TTL_SECONDS, nx=True)
        except Exception as exc:  # noqa: BLE001
            raise DraftStoreUnavailable("draft_store_unavailable") from exc
        if not created:
            existing_id = client.get(request_key)
            existing = self._read(self.session_key(str(existing_id or "")))
            if existing is None:
                raise DraftConflict("request_conflict")
            if existing.get("object_type") != session.get("object_type") or existing.get(
                "operation"
            ) != session.get("operation"):
                raise DraftConflict("request_conflict")
            if (existing.get("brief") or session.get("brief")) and existing.get("brief_input_hash") != session.get("brief_input_hash"):
                raise DraftConflict("request_conflict")
            return existing
        payload = {**session, "owner_user_id": user_id, "created_at": _now_ms(), "updated_at": _now_ms()}
        try:
            client.set(self.session_key(session_id), _dumps(payload), ex=AUTHORING_SESSION_TTL_SECONDS)
        except Exception as exc:  # noqa: BLE001
            raise DraftStoreUnavailable("draft_store_unavailable") from exc
        return payload

    def restore_form_session(self, *, user_id: str, session: dict[str, Any]) -> dict[str, Any]:
        """Only a PG-owned form identity can restore a fresh, lease-free session.

        NX elects one restored session; contenders reuse its ordinary CAS/lease.
        This does not extend or recover professional-mode sessions.
        """
        if not session.get('form_source') or not session.get('session_id'):
            raise DraftConflict('form_source_required')
        payload = {**session, 'owner_user_id': user_id, 'created_at': _now_ms(), 'updated_at': _now_ms()}
        try:
            self._redis().set(self.session_key(session['session_id']), _dumps(payload),
                              ex=AUTHORING_SESSION_TTL_SECONDS, nx=True)
        except Exception as exc:
            raise DraftStoreUnavailable('draft_store_unavailable') from exc
        return self.get_session(user_id=user_id, session_id=session['session_id'])

    def confirm_form_source(self, *, user_id, session_id, source):
        """Host-only re-confirmation after a failed apply/re-prepare, same PG identity."""
        def mutate(current):
            old = current.get('form_source') or {}
            if any(old.get(k) != source.get(k) for k in ('form_draft_id', 'source_revision', 'source_hash')):
                raise DraftConflict('form_source_changed')
            if current['state'] in {'applying', 'modifying', 'applied_unpublished', 'discarded'}:
                raise DraftConflict('apply_in_progress')
            current['form_source'] = source
            return current
        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def set_bundle_assets(self, *, user_id, session_id, expected_revision, state, candidate,
                          operation_id=None, payload=None):
        """Host-only asset CAS; replay does not advance a revision."""
        from copy import deepcopy
        def mutate(current):
            receipts = current.get('asset_operation_receipts') or {}
            if operation_id in receipts:
                if receipts[operation_id]['payload'] != payload:
                    raise DraftConflict('asset_operation_replay_conflict')
                return current
            if current.get('state') != 'ready' or (current.get('active_turn') or {}).get('state') == 'running':
                raise DraftConflict('asset_operation_session_busy')
            if current['revision'] != expected_revision:
                raise DraftConflict('revision_conflict')
            current['bundle_asset_state'] = deepcopy(state)
            current['current_valid_snapshot'] = deepcopy(candidate)
            current['previous_valid_snapshot'] = None
            current['revision'] += 1
            current['last_diff'] = None
            current['coverage'] = None
            current['validation'] = {'blocking': ['asset_review_required']}
            current['asset_review_required'] = bool(operation_id)
            if operation_id:
                from app.services.general_authoring_session_service import _public_session
                receipts[operation_id] = {'payload': payload, 'result': deepcopy(_public_session(current))}
                current['asset_operation_receipts'] = receipts
            return current
        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def get_session(self, *, user_id: str, session_id: str) -> dict[str, Any]:
        payload = self._read(self.session_key(session_id))
        if payload is None:
            raise DraftNotFound("session_expired")
        if payload.get("owner_user_id") != user_id:
            raise DraftAccessDenied("resource_access_denied")
        return payload

    def _session_update(
        self,
        *,
        user_id: str,
        session_id: str,
        mutate: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        def guarded(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("owner_user_id") != user_id:
                raise DraftAccessDenied("resource_access_denied")
            return mutate(current)

        try:
            return self._watch_update(key=self.session_key(session_id), mutate=guarded)
        except DraftNotFound:
            raise DraftNotFound("session_expired") from None

    def update_brief(self, *, user_id, session_id, expected_revision, expected_brief_revision, brief, confirm=False):
        def mutate(current):
            if current.get("state") != "ready":
                raise DraftConflict("turn_in_progress")
            previous = current.get("brief")
            if not previous or int(current["revision"]) != expected_revision or previous["revision"] != expected_brief_revision:
                raise DraftConflict("revision_conflict")
            if brief["route"]["object_type"] != current["object_type"]:
                raise DraftConflict("brief_route_changed")
            if confirm:
                if brief["content_hash"] != previous["content_hash"]:
                    raise DraftConflict("brief_confirmation_required")
                brief["confirmation"] = {"brief_revision": brief["revision"], "content_hash": brief["content_hash"],
                                         "confirmed_by": user_id, "confirmed_at": _now_ms()}
            current["brief"] = brief
            current["brief_phase"] = "confirmed" if confirm else "review"
            current["coverage"] = None
            return current
        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def begin_turn(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        expected_revision: int,
    ) -> dict[str, Any]:
        """Take the single turn lease.  Concurrent turns on one session get 409."""

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if current.get("brief") and current.get("cancelled_brief_turn_id") == turn_id:
                raise DraftConflict("cancelled_by_user")
            state = str(current.get("state") or "")
            active = current.get("active_turn") if isinstance(current.get("active_turn"), dict) else None
            if active and str(active.get("turn_id") or "") == turn_id and active.get("state") == "running":
                raise DraftConflict("turn_in_progress")
            if state == "modifying":
                raise DraftConflict("turn_in_progress")
            if state == "applying":
                raise DraftConflict("apply_in_progress")
            if state in {"discarded", "applied_unpublished"}:
                raise DraftConflict("request_conflict")
            if int(current.get("revision") or 0) != int(expected_revision):
                raise DraftConflict("revision_conflict")
            from app.services.skill_brief import assert_confirmed
            _brief_guard(assert_confirmed, current)
            current["state"] = "modifying"
            current["active_turn"] = {
                "turn_id": turn_id,
                "expected_revision": int(expected_revision),
                "state": "running",
                "reason_code": None,
                "started_at": _now_ms(),
                "brief_hash": (current.get("brief") or {}).get("content_hash"),
            }
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def commit_turn(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        expected_revision: int,
        candidate: dict[str, Any],
        diff: dict[str, Any],
        validation: dict[str, Any],
        conversation_entries: list[dict[str, Any]] | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically promote a validated candidate to the new current revision."""

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            active = current.get("active_turn") if isinstance(current.get("active_turn"), dict) else {}
            # A late model response must never overwrite a cancelled turn or a
            # revision that moved on while it was in flight.
            if str(active.get("turn_id") or "") != turn_id or active.get("state") != "running":
                raise DraftConflict("cancelled_by_user")
            if int(current.get("revision") or 0) != int(expected_revision):
                raise DraftConflict("revision_conflict")
            from app.services.skill_brief import assert_coverage
            if active.get("brief_hash") != (current.get("brief") or {}).get("content_hash"):
                raise DraftConflict("brief_confirmation_required")
            current["coverage"] = _brief_guard(assert_coverage, current, candidate)
            current["previous_valid_snapshot"] = current.get("current_valid_snapshot")
            current["current_valid_snapshot"] = candidate
            current["revision"] = int(expected_revision) + 1
            current["last_diff"] = diff
            current["validation"] = validation
            current["asset_review_required"] = False
            current["state"] = "ready"
            current["active_turn"] = {**active, "state": "succeeded", "reason_code": None}
            if conversation_entries:
                conversation = current.get("conversation") if isinstance(current.get("conversation"), list) else []
                current["conversation"] = (conversation + conversation_entries)
            if provenance:
                current["authoring_model_provenance"] = provenance
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def complete_reply_turn(
        self, *, user_id: str, session_id: str, turn_id: str,
        turn_type: str, conversation_entries: list[dict[str, Any]],
        reason_code: str | None = None, turn_validation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Finish a question/refusal without changing draft or Apply eligibility."""
        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            active = current.get("active_turn") or {}
            if active.get("turn_id") != turn_id or active.get("state") != "running":
                raise DraftConflict("cancelled_by_user")
            current["state"] = "ready"
            current["active_turn"] = {**active, "state": "failed" if reason_code else "succeeded", "reason_code": reason_code, "turn_type": turn_type}
            if turn_validation is not None:
                current["active_turn"]["validation"] = turn_validation
            current["conversation"] = ((current.get("conversation") or []) + conversation_entries)
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def fail_turn(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        reason_code: str,
        validation: dict[str, Any] | None = None,
        turn_validation: dict[str, Any] | None = None,
        conversation_entries: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Discard the whole candidate; current revision and snapshot stay put."""

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            active = current.get("active_turn") if isinstance(current.get("active_turn"), dict) else {}
            if str(active.get("turn_id") or "") != turn_id:
                return current
            if active.get("state") == "cancelled":
                # Keep the user-visible cancellation reason.
                current["state"] = "ready"
                return current
            current["state"] = "ready"
            failed = {**active, "state": "failed", "reason_code": reason_code}
            # This round's own findings live on the turn, not on the session, so
            # they can be shown without pretending the last valid candidate
            # became unapplicable.  ``begin_turn`` writes a fresh active_turn, so
            # they never outlive the round that produced them.
            if turn_validation is not None:
                failed["validation"] = turn_validation
            current["active_turn"] = failed
            # A failed round must never change the Apply eligibility of the last
            # valid snapshot: its own validation stays authoritative.  Round
            # blocking is carried by active_turn instead.  Only a session that
            # has no valid snapshot yet records this round's blocking.
            if validation is not None and current.get("current_valid_snapshot") is None:
                current["validation"] = validation
            if conversation_entries:
                conversation = current.get("conversation") if isinstance(current.get("conversation"), list) else []
                current["conversation"] = (conversation + conversation_entries)
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def cancel_turn(self, *, user_id: str, session_id: str, turn_id: str) -> dict[str, Any]:
        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            active = current.get("active_turn") if isinstance(current.get("active_turn"), dict) else {}
            if str(active.get("turn_id") or "") != turn_id:
                # Confirm can still be checking routes/resources when the
                # browser cancels. Remember this exact upcoming turn so it
                # cannot acquire a lease later and call the model after stop.
                if current.get("brief") and current.get("state") == "ready":
                    current["cancelled_brief_turn_id"] = turn_id
                    return current
                raise DraftConflict("request_conflict")
            if active.get("state") != "running":
                return current
            if current.get("brief"):
                current["cancelled_brief_turn_id"] = turn_id
            current["active_turn"] = {**active, "state": "cancelled", "reason_code": "cancelled_by_user"}
            current["state"] = "ready"
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def undo_session(self, *, user_id: str, session_id: str, expected_revision: int) -> dict[str, Any]:
        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if str(current.get("state") or "") != "ready":
                raise DraftConflict("turn_in_progress")
            if int(current.get("revision") or 0) != int(expected_revision):
                raise DraftConflict("revision_conflict")
            previous = current.get("previous_valid_snapshot")
            if previous is None:
                raise DraftConflict("candidate_invalid")
            from app.services.skill_brief import assert_coverage
            current["coverage"] = _brief_guard(assert_coverage, current, previous)
            current["current_valid_snapshot"] = previous
            current["previous_valid_snapshot"] = None
            current["revision"] = int(expected_revision) + 1
            current["last_diff"] = {"kind": "undo", "entries": []}
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def discard_session(self, *, user_id: str, session_id: str, expected_revision: int) -> dict[str, Any]:
        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if str(current.get("state") or "") == "applied_unpublished":
                raise DraftConflict("request_conflict")
            if int(current.get("revision") or 0) != int(expected_revision):
                raise DraftConflict("revision_conflict")
            current["state"] = "discarded"
            current["current_valid_snapshot"] = None
            current["previous_valid_snapshot"] = None
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def acquire_session_apply(
        self,
        *,
        user_id: str,
        session_id: str,
        expected_revision: int,
        apply_request_id: str,
        brief_review_hash: str | None = None,
    ) -> dict[str, Any]:
        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            state = str(current.get("state") or "")
            if state == "applied_unpublished":
                return current
            if state == "modifying":
                raise DraftConflict("turn_in_progress")
            if state == "discarded":
                raise DraftConflict("request_conflict")
            lease_expires = int(current.get("apply_lease_expires_at") or 0)
            if state == "applying" and lease_expires > _now_ms():
                raise DraftConflict("apply_in_progress")
            if int(current.get("revision") or 0) != int(expected_revision):
                raise DraftConflict("revision_conflict")
            if current.get("asset_review_required"):
                raise DraftConflict("asset_review_required")
            if current.get("current_valid_snapshot") is None:
                raise DraftConflict("candidate_invalid")
            if (current.get("operation") == "revise" and (current.get("base") or {}).get("runtime_mode") == "deep_agent"
                    and not current.get("bundle_asset_state")):
                raise DraftConflict("asset_session_reopen_required")
            from app.services.authoring_form_assembler import validate_form_source
            errors = validate_form_source(current, current['current_valid_snapshot'])
            if errors:
                raise DraftConflict(errors[0])
            from app.services.skill_brief import assert_coverage
            current["coverage"] = _brief_guard(assert_coverage, current, current["current_valid_snapshot"])
            if current.get("brief"):
                if not current.get("coverage") or brief_review_hash != current["coverage"]["candidate_hash"]:
                    raise DraftConflict("brief_review_required")
                current["coverage"]["semantic_review_state"] = "user_reviewed"
                current["coverage"]["reviewed_by"] = user_id
                current["coverage"]["reviewed_at"] = _now_ms()
            current["state"] = "applying"
            current["apply_request_id"] = apply_request_id
            current["apply_lease_expires_at"] = _now_ms() + AUTHORING_APPLY_LEASE_SECONDS * 1000
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def finish_session_apply(
        self,
        *,
        user_id: str,
        session_id: str,
        skill_id: str,
        version_id: str,
        editor_kind: str,
        editor_url: str,
    ) -> dict[str, Any]:
        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            current.update({
                "state": "applied_unpublished",
                "apply_result": {
                    "skill_id": skill_id,
                    "skill_version_id": version_id,
                    "editor_kind": editor_kind,
                    "editor_url": editor_url,
                },
                "apply_lease_expires_at": None,
            })
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    def fail_session_apply(self, *, user_id: str, session_id: str, reason_code: str) -> dict[str, Any]:
        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if str(current.get("state") or "") != "applying":
                return current
            current["state"] = "ready"
            current["apply_lease_expires_at"] = None
            validation = current.get("validation") if isinstance(current.get("validation"), dict) else {}
            current["validation"] = {**validation, "blocking": [reason_code]}
            return current

        return self._session_update(user_id=user_id, session_id=session_id, mutate=mutate)

    @staticmethod
    def analysis_keys(user_id: str, form_id: str, analysis_id: str) -> tuple[str, str]:
        # Hash identity components so ':' in an owner/form id cannot alias keys.
        import hashlib
        owner_form = hashlib.sha256(_dumps({'owner': user_id, 'form': form_id}).encode()).hexdigest()
        return (f'yxdp2:general-authoring:analysis:{owner_form}:{analysis_id}',
                f'yxdp2:general-authoring:analysis-head:{owner_form}')

    def _analysis_update(self, *, user_id, form_id, analysis_id, mutate):
        """Atomic group+form head CAS. Never touches candidate/session keys."""
        from redis.exceptions import WatchError
        key, head_key = self.analysis_keys(user_id, form_id, analysis_id)
        for _ in range(4):
            try:
                with self._redis().pipeline() as pipe:
                    pipe.watch(key, head_key)
                    current, head = _loads(pipe.get(key)), _loads(pipe.get(head_key))
                    if current is not None and current['owner_user_id'] != user_id:
                        raise DraftAccessDenied('analysis_access_denied')
                    updated, head = mutate(current, head)
                    pipe.multi()
                    pipe.set(key, _dumps(updated), ex=AUTHORING_DRAFT_TTL_SECONDS)
                    pipe.set(head_key, _dumps(head), ex=AUTHORING_DRAFT_TTL_SECONDS)
                    pipe.execute()
                    return updated
            except (DraftNotFound, DraftAccessDenied, DraftConflict):
                raise
            except WatchError:
                continue
            except Exception as exc:
                raise DraftStoreUnavailable('draft_store_unavailable') from exc
        raise DraftConflict('concurrent_update')

    @staticmethod
    def _analysis_refresh(current, head, now):
        if current is None or head is None:
            raise DraftNotFound('analysis_expired')
        if (head.get('analysis_id') != current['analysis_id'] or
                head.get('snapshot_hash') != current['snapshot_hash']):
            current['status'] = 'stale'
            for t in current['targets']:
                t['status'] = 'stale'
                t['reason_code'] = 'snapshot_changed'
        elif current['status'] not in ('cancelled', 'stale') and now >= current['deadline']:
            for t in current['targets']:
                if t['status'] in ('pending', 'running'):
                    t.update(status='failed', reason_code='analysis_timeout')
                    if t['attempt_id'] in t['attempts']:
                        t['attempts'][t['attempt_id']].update(status='failed', reason_code='analysis_timeout', finished_at=now)
        if current['status'] not in ('cancelled', 'stale'):
            statuses = [t['status'] for t in current['targets']]
            current['status'] = ('running' if 'running' in statuses else
                'completed' if all(s == 'completed' for s in statuses) else
                'partial' if 'completed' in statuses else
                'ready' if 'pending' in statuses else 'failed')
        return current

    def create_analysis(self, *, user_id, payload):
        def mutate(current, head):
            if current is not None:
                if current['request_hash'] != payload['request_hash']:
                    raise DraftConflict('analysis_request_conflict')
                return self._analysis_refresh(current, head, payload['started_at']), head
            if head and (head['revision'] > payload['revision'] or
                    (head['revision'] == payload['revision'] and head.get('form_hash') is not None and head['form_hash'] != payload['form_hash'])):
                raise DraftConflict('analysis_revision_conflict')
            head = {**(head or {}), 'analysis_id': payload['analysis_id'],
                    'revision': payload['revision'], 'form_hash': payload['form_hash'],
                    'snapshot_hash': payload['snapshot_hash']}
            return {**payload, 'owner_user_id': user_id}, head
        return self._analysis_update(user_id=user_id, form_id=payload['form_draft_id'],
                                     analysis_id=payload['analysis_id'], mutate=mutate)

    def get_analysis(self, *, user_id, form_id, analysis_id, now=None):
        now = time.time() if now is None else now
        return self._analysis_update(user_id=user_id, form_id=form_id, analysis_id=analysis_id,
            mutate=lambda c, h: (self._analysis_refresh(c, h, now), h))

    def claim_analysis_target(self, *, user_id, form_id, analysis_id, target_id,
                              attempt_id, snapshot_hash, now):
        claimed = False
        def mutate(current, head):
            nonlocal claimed
            claimed = False
            current = self._analysis_refresh(current, head, now)
            if current['snapshot_hash'] != snapshot_hash:
                raise DraftConflict('analysis_snapshot_conflict')
            target = next((t for t in current['targets'] if t['target_id'] == target_id), None)
            if target is None:
                raise DraftConflict('analysis_target_unknown')
            # Historical attempt ids are idempotent even after a manual retry.
            if attempt_id in target['attempts'] or target['status'] == 'completed':
                return current, head
            if current['status'] in ('cancelled', 'stale') or now >= current['deadline']:
                raise DraftConflict('analysis_not_active')
            active = head.get('active')
            if active and active['expires_at'] > now:
                raise DraftConflict('analysis_target_running')
            target.update(status='running', reason_code=None, attempt_id=attempt_id,
                          attempt_count=target['attempt_count'] + 1)
            target['attempts'][attempt_id] = {'status': 'running', 'started_at': now,
                'audit_source_id': f'general_authoring_analysis:{analysis_id}:{target_id}:{attempt_id}'}
            claimed = True
            head['active'] = {'analysis_id': analysis_id, 'target_id': target_id,
                              'attempt_id': attempt_id, 'expires_at': current['deadline']}
            current['status'] = 'running'
            return current, head
        result = self._analysis_update(user_id=user_id, form_id=form_id, analysis_id=analysis_id, mutate=mutate)
        return result, claimed

    def finish_analysis_target(self, *, user_id, form_id, analysis_id, target_id,
                               attempt_id, status, reason_code, envelope=None,
                               model_analyzed=False, usage=None, out_of_target_dropped=0, now):
        def mutate(current, head):
            current = self._analysis_refresh(current, head, now)
            target = next(t for t in current['targets'] if t['target_id'] == target_id)
            if target['attempt_id'] != attempt_id:
                return current, head
            if target['status'] == 'running':
                target.update(status=status, reason_code=reason_code, model_analyzed=model_analyzed)
                if envelope is not None:
                    target['envelope'] = envelope
            # Retain invocation metadata even for cancelled/stale/late returns;
            # original HTTP cost is recorded by LLMClient before this CAS.
            record = target['attempts'].get(attempt_id, {})
            record.update(status=target['status'], finished_at=now, reason_code=target['reason_code'])
            record['out_of_target_dropped'] = out_of_target_dropped
            if usage:
                record['usage'] = usage
            target['attempts'][attempt_id] = record
            active = head.get('active')
            if active and (active['analysis_id'], active['target_id'], active['attempt_id']) == (analysis_id, target_id, attempt_id):
                head['active'] = None
            return self._analysis_refresh(current, head, now), head
        return self._analysis_update(user_id=user_id, form_id=form_id, analysis_id=analysis_id, mutate=mutate)

    def cancel_analysis(self, *, user_id, form_id, analysis_id, now):
        def mutate(current, head):
            current = self._analysis_refresh(current, head, now)
            if current['status'] not in ('completed', 'failed', 'stale'):
                current['status'] = 'cancelled'
                for t in current['targets']:
                    if t['status'] in ('pending', 'running'):
                        t.update(status='cancelled', reason_code='analysis_cancelled')
            return current, head
        return self._analysis_update(user_id=user_id, form_id=form_id, analysis_id=analysis_id, mutate=mutate)

    def stale_analysis(self, *, user_id, form_id, analysis_id, now):
        """Form owner calls on saved edits/selection/dependency changes in PR4."""
        def mutate(current, head):
            current = self._analysis_refresh(current, head, now)
            current['status'] = 'stale'
            for t in current['targets']:
                t.update(status='stale', reason_code='snapshot_changed')
            return current, head
        return self._analysis_update(user_id=user_id, form_id=form_id, analysis_id=analysis_id, mutate=mutate)


    def invalidate_form_analysis(self, *, user_id, form_id, revision):
        """Revision barrier includes races where initialization has not run yet."""
        from redis.exceptions import WatchError
        _, head_key = self.analysis_keys(user_id, form_id, '')
        for _ in range(4):
            try:
                with self._redis().pipeline() as pipe:
                    pipe.watch(head_key)
                    head = _loads(pipe.get(head_key)) or {}
                    if head.get('revision', -1) >= revision:
                        return
                    head.update(revision=revision, form_hash=None, snapshot_hash=None)
                    pipe.multi()
                    pipe.set(head_key, _dumps(head), ex=AUTHORING_DRAFT_TTL_SECONDS)
                    pipe.execute()
                    return
            except WatchError:
                continue
            except Exception as exc:
                raise DraftStoreUnavailable('draft_store_unavailable') from exc
        raise DraftStoreUnavailable('draft_store_unavailable')

    def cancel_form_analysis(self, *, user_id, form_id):
        _, head_key = self.analysis_keys(user_id, form_id, '')
        try:
            head = _loads(self._redis().get(head_key))
        except Exception as exc:
            raise DraftStoreUnavailable('draft_store_unavailable') from exc
        if head and head.get('analysis_id'):
            try:
                self.cancel_analysis(user_id=user_id, form_id=form_id,
                                     analysis_id=head['analysis_id'], now=time.time())
            except DraftNotFound:
                pass  # Temporary results have expired; PG generation remains valid.
