"""Progress event model for streaming workflow status to clients."""
from __future__ import annotations

import abc
import asyncio
import json
import logging
import time
import threading
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger(__name__)

# ─── Node name → Chinese label mapping ────────────────────────────────

NODE_LABELS: dict[str, str] = {
    "ingest_case": "读取医疗文档",
    "parse_pdf": "解析 PDF 文档",
    "chunk_and_index": "分段索引",
    "extract_patient_facts": "提取患者信息",
    "load_skill_version": "加载 Skill 版本",
    "build_document_sections": "识别病历文书",
    "populate_chart_assets": "写入病历文书索引",
    "run_skill_reasoning": "执行 Skill 推理",
    "retrieve_evidence": "检索证据",
    "bind_evidence": "绑定证据",
    "assess_findings": "AI 评估结果",
    "postprocess_findings": "结果后处理",
    "generate_report": "生成报告",
    "finalize": "完成任务",
    # Blocked paths
    "blocked_ingest": "输入校验失败",
    "blocked_skills": "缺少已发布 Skill",
}

# Ordered list of main-path nodes for progress bar.
MAIN_NODE_ORDER: list[str] = [
    "ingest_case",
    "parse_pdf",
    "chunk_and_index",
    "extract_patient_facts",
    "load_skill_version",
    "build_document_sections",
    "populate_chart_assets",
    "run_skill_reasoning",
    "retrieve_evidence",
    "bind_evidence",
    "assess_findings",
    "postprocess_findings",
    "generate_report",
    "finalize",
]

# ─── Phase groups for UI display ──────────────────────────────────────

PHASE_GROUPS: list[dict] = [
    {
        "phase": 1,
        "label": "解析医疗文档",
        "nodes": ["ingest_case", "parse_pdf", "chunk_and_index"],
    },
    {
        "phase": 2,
        "label": "提取患者信息",
        "nodes": ["extract_patient_facts", "load_skill_version", "build_document_sections", "populate_chart_assets"],
    },
    {
        "phase": 3,
        "label": "AI 推理与证据检索",
        "nodes": ["run_skill_reasoning", "retrieve_evidence", "bind_evidence", "assess_findings", "postprocess_findings"],
    },
    {
        "phase": 4,
        "label": "生成分析报告",
        "nodes": ["generate_report", "finalize"],
    },
]


@dataclass
class ProgressEvent:
    """A single progress update from the workflow."""

    node: str
    status: str          # "start" | "done" | "error" | "skip"
    label: str = ""
    detail: str = ""
    elapsed_s: float = 0.0
    step_index: int = 0  # 0-based index in MAIN_NODE_ORDER
    total_steps: int = len(MAIN_NODE_ORDER)
    phase: int = 0       # 1-4, computed from PHASE_GROUPS

    def to_dict(self) -> dict:
        return {
            "node": self.node,
            "status": self.status,
            "label": self.label or NODE_LABELS.get(self.node, self.node),
            "detail": self.detail,
            "elapsed_s": round(self.elapsed_s, 2),
            "step_index": self.step_index,
            "total_steps": self.total_steps,
            "phase": self.phase,
        }


def _get_phase(node_name: str) -> int:
    """Return 1-based phase number for a node, or 0 if not found."""
    for group in PHASE_GROUPS:
        if node_name in group["nodes"]:
            return group["phase"]
    return 0


# Callback type: a function that receives a ProgressEvent
ProgressCallback = Callable[[ProgressEvent], None]


def noop_callback(event: ProgressEvent) -> None:
    """Default no-op callback when no progress tracking is needed."""
    pass


def make_node_wrapper(
    node_fn,
    node_name: str,
    callback: ProgressCallback,
    timer: dict,
):
    """Wrap a LangGraph node function to emit start/done progress events."""

    def wrapped(state):
        step_index = MAIN_NODE_ORDER.index(node_name) if node_name in MAIN_NODE_ORDER else -1
        label = NODE_LABELS.get(node_name, node_name)
        phase = _get_phase(node_name)

        callback(ProgressEvent(
            node=node_name,
            status="start",
            label=label,
            step_index=step_index,
            phase=phase,
        ))

        t0 = time.monotonic()
        try:
            result = node_fn(state)
            elapsed = time.monotonic() - t0
            callback(ProgressEvent(
                node=node_name,
                status="done",
                label=label,
                elapsed_s=elapsed,
                step_index=step_index,
                phase=phase,
            ))
            return result
        except Exception as exc:
            elapsed = time.monotonic() - t0
            callback(ProgressEvent(
                node=node_name,
                status="error",
                label=label,
                detail=str(exc)[:200],
                elapsed_s=elapsed,
                step_index=step_index,
                phase=phase,
            ))
            raise

    return wrapped


# ─── Abstract progress backend ────────────────────────────────────────

class ProgressBackend(abc.ABC):
    """Abstract interface for progress event storage and pub/sub."""

    @abc.abstractmethod
    def push_event(self, run_id: str, event_dict: dict) -> None:
        ...

    @abc.abstractmethod
    def push_terminal(self, run_id: str, event_dict: dict) -> None:
        """Push a terminal event (complete/error) that signals end of stream."""
        ...

    @abc.abstractmethod
    def get_progress(self, run_id: str) -> dict | None:
        ...

    @abc.abstractmethod
    async def subscribe(self, run_id: str):
        """Async generator yielding event dicts."""
        ...

    @abc.abstractmethod
    def cleanup(self, run_id: str) -> None:
        ...


# ─── In-memory backend (original logic) ───────────────────────────────

class MemoryProgressBackend(ProgressBackend):
    """Stores progress events in-process dicts. Works without Redis."""

    def __init__(self):
        self._store: dict[str, dict] = {}
        self._subscribers: dict[str, list[tuple[asyncio.Queue, asyncio.AbstractEventLoop]]] = {}
        self._lock = threading.Lock()

    def _ensure_store(self, run_id: str) -> dict:
        if run_id not in self._store:
            self._store[run_id] = {
                "events": [],
                "current_node": None,
                "current_phase": 0,
                "done": False,
                "error": None,
            }
        return self._store[run_id]

    def push_event(self, run_id: str, event_dict: dict) -> None:
        with self._lock:
            store = self._ensure_store(run_id)
            store["events"].append(event_dict)
            store["current_node"] = event_dict.get("node")
            store["current_phase"] = event_dict.get("phase", 0)

            if event_dict.get("status") == "error":
                store["error"] = event_dict.get("detail")
            if event_dict.get("node") == "finalize" and event_dict.get("status") == "done":
                store["done"] = True

            subscribers = list(self._subscribers.get(run_id, []))

        for q, loop in subscribers:
            try:
                loop.call_soon_threadsafe(q.put_nowait, event_dict)
            except Exception:
                pass

    def push_terminal(self, run_id: str, event_dict: dict) -> None:
        with self._lock:
            store = self._ensure_store(run_id)
            store["done"] = True
            if event_dict.get("type") == "error":
                store["error"] = event_dict.get("detail")
            store["events"].append(event_dict)
            subscribers = list(self._subscribers.get(run_id, []))

        for q, loop in subscribers:
            try:
                loop.call_soon_threadsafe(q.put_nowait, event_dict)
            except Exception:
                pass

    def get_progress(self, run_id: str) -> dict | None:
        with self._lock:
            return self._store.get(run_id)

    async def subscribe(self, run_id: str):
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        with self._lock:
            store = self._store.get(run_id)
            if store:
                for event in store["events"]:
                    queue.put_nowait(event)
            if not self._subscribers.get(run_id):
                self._subscribers[run_id] = []
            self._subscribers[run_id].append((queue, loop))

        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                except asyncio.TimeoutError:
                    yield {"type": "keepalive"}
                    continue

                yield event

                if event.get("type") in ("complete", "error"):
                    break
        finally:
            with self._lock:
                subs = self._subscribers.get(run_id, [])
                try:
                    subs.remove((queue, loop))
                except ValueError:
                    pass

    def cleanup(self, run_id: str) -> None:
        with self._lock:
            self._store.pop(run_id, None)
            self._subscribers.pop(run_id, None)


# ─── Redis backend ────────────────────────────────────────────────────

_REDIS_TTL = 600  # seconds


class RedisProgressBackend(ProgressBackend):
    """Uses Redis pub/sub + hash for cross-process progress streaming."""

    def __init__(self, redis_url: str):
        import redis as _redis
        self._redis_url = redis_url
        try:
            self._sync_client = _redis.from_url(redis_url, decode_responses=True)
            self._sync_client.ping()
            logger.info("RedisProgressBackend connected to %s", redis_url)
        except Exception as exc:
            logger.warning("RedisProgressBackend failed to connect: %s", exc)
            raise  # caller will fall back to memory

    def _channel(self, run_id: str) -> str:
        return f"progress:{run_id}"

    def _state_key(self, run_id: str) -> str:
        return f"progress:state:{run_id}"

    def _push(self, run_id: str, event_dict: dict, is_terminal: bool = False) -> None:
        state_key = self._state_key(run_id)
        events_key = f"progress:events:{run_id}"
        state_update = {}
        if is_terminal:
            state_update["done"] = "1"
            state_update["final_status"] = str(event_dict.get("status") or "")
            if event_dict.get("type") == "error":
                state_update["error"] = event_dict.get("detail", "")
        else:
            state_update["current_node"] = event_dict.get("node", "")
            state_update["current_phase"] = str(event_dict.get("phase", 0))
            if event_dict.get("status") == "error":
                state_update["error"] = event_dict.get("detail", "")
            if event_dict.get("node") == "finalize" and event_dict.get("status") == "done":
                state_update["done"] = "1"

        delays = (0.0, 0.1, 0.5, 2.0)
        last_exc: Exception | None = None
        for delay in delays:
            if delay:
                time.sleep(delay)
            try:
                pipe = self._sync_client.pipeline(transaction=False)
                if state_update:
                    pipe.hset(state_key, mapping=state_update)
                pipe.rpush(events_key, json.dumps(event_dict))
                pipe.publish(self._channel(run_id), json.dumps(event_dict))
                pipe.expire(state_key, _REDIS_TTL)
                pipe.expire(events_key, _REDIS_TTL)
                pipe.execute()
                return
            except Exception as exc:
                last_exc = exc
                logger.warning("RedisProgressBackend._push failed for run_id=%s: %s", run_id, exc)

        logger.error("sse.broadcast_retry_exhausted run_id=%s error=%s", run_id, last_exc)
        if last_exc is not None:
            raise last_exc

    def push_event(self, run_id: str, event_dict: dict) -> None:
        self._push(run_id, event_dict, is_terminal=False)

    def push_terminal(self, run_id: str, event_dict: dict) -> None:
        self._push(run_id, event_dict, is_terminal=True)

    def get_progress(self, run_id: str) -> dict | None:
        try:
            state_key = self._state_key(run_id)
            events_key = f"progress:events:{run_id}"

            state_data = self._sync_client.hgetall(state_key)
            if not state_data:
                return None

            raw_events = self._sync_client.lrange(events_key, 0, -1)
            events = [json.loads(e) for e in raw_events]

            return {
                "events": events,
                "current_node": state_data.get("current_node"),
                "current_phase": int(state_data.get("current_phase", 0)),
                "done": state_data.get("done") == "1",
                "error": state_data.get("error"),
            }
        except Exception as exc:
            logger.warning("RedisProgressBackend.get_progress failed: %s", exc)
            return None

    async def subscribe(self, run_id: str):
        import redis.asyncio as aioredis

        try:
            r = aioredis.from_url(self._redis_url, decode_responses=True)
        except Exception as exc:
            logger.warning("RedisProgressBackend.subscribe failed to connect: %s", exc)
            return

        pubsub = r.pubsub()
        try:
            await pubsub.subscribe(self._channel(run_id))

            # Replay existing events
            events_key = f"progress:events:{run_id}"
            try:
                raw_events = await r.lrange(events_key, 0, -1)
                for raw in raw_events:
                    event = json.loads(raw)
                    yield event
                    if event.get("type") in ("complete", "error"):
                        return
            except Exception as exc:
                logger.warning("RedisProgressBackend replay failed: %s", exc)

            # Listen for new events
            while True:
                try:
                    msg = await asyncio.wait_for(
                        pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0),
                        timeout=30.0,
                    )
                except asyncio.TimeoutError:
                    yield {"type": "keepalive"}
                    continue

                if msg is None:
                    continue

                if msg["type"] == "message":
                    event = json.loads(msg["data"])
                    yield event
                    if event.get("type") in ("complete", "error"):
                        break
        finally:
            await pubsub.unsubscribe(self._channel(run_id))
            await pubsub.aclose()
            await r.aclose()

    def cleanup(self, run_id: str) -> None:
        try:
            pipe = self._sync_client.pipeline(transaction=False)
            pipe.delete(self._state_key(run_id))
            pipe.delete(f"progress:events:{run_id}")
            pipe.execute()
        except Exception as exc:
            logger.warning("RedisProgressBackend.cleanup failed: %s", exc)


# ─── Backend singleton ────────────────────────────────────────────────

_backend: ProgressBackend | None = None
_backend_lock = threading.Lock()


def get_backend() -> ProgressBackend:
    """Return the progress backend, trying Redis first, falling back to memory."""
    global _backend
    if _backend is not None:
        return _backend

    with _backend_lock:
        # Double-check inside lock
        if _backend is not None:
            return _backend

        # Try Redis
        try:
            from app.core.config import get_settings
            settings = get_settings()
            redis_url = getattr(settings, "redis_url", None)
            if redis_url:
                _backend = RedisProgressBackend(redis_url)
                return _backend
        except Exception as exc:
            logger.warning("Failed to initialize RedisProgressBackend, falling back to memory: %s", exc)

        _backend = MemoryProgressBackend()
        return _backend


# ─── Public API (delegates to the backend) ────────────────────────────

def push_event(run_id: str, event: ProgressEvent) -> None:
    """Write a progress event and notify all SSE subscribers."""
    event_dict = event.to_dict()
    backend = get_backend()
    try:
        backend.push_event(run_id, event_dict)
    except Exception:
        # If Redis backend fails mid-flight, fall back to memory
        _fallback_to_memory()
        get_backend().push_event(run_id, event_dict)


def push_complete(run_id: str, final_status: str = "success") -> None:
    """Push a synthetic 'complete' event to signal workflow end."""
    complete_dict = {
        "type": "complete",
        "status": final_status,
        "node": "__complete__",
    }
    backend = get_backend()
    try:
        backend.push_terminal(run_id, complete_dict)
    except Exception:
        _fallback_to_memory()
        get_backend().push_terminal(run_id, complete_dict)


def push_error(run_id: str, error_msg: str) -> None:
    """Push a synthetic 'error' event when workflow fails."""
    error_dict = {
        "type": "error",
        "status": "error",
        "node": "__error__",
        "detail": error_msg[:500],
    }
    backend = get_backend()
    try:
        backend.push_terminal(run_id, error_dict)
    except Exception:
        _fallback_to_memory()
        get_backend().push_terminal(run_id, error_dict)


def get_progress(run_id: str) -> dict | None:
    """Get current progress snapshot for a run."""
    return get_backend().get_progress(run_id)


async def subscribe(run_id: str):
    """Async generator that yields new progress events for SSE streaming."""
    async for event in get_backend().subscribe(run_id):
        yield event


def cleanup(run_id: str) -> None:
    """Remove progress data for a completed run."""
    get_backend().cleanup(run_id)


def _fallback_to_memory() -> None:
    """Switch the global backend to in-memory if Redis fails."""
    global _backend
    with _backend_lock:
        if not isinstance(_backend, MemoryProgressBackend):
            logger.warning("Switching progress backend to in-memory fallback")
            _backend = MemoryProgressBackend()
