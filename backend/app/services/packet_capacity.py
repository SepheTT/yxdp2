"""Four shared PostgreSQL session slots, and the existing parent HTTP budget.

Only packet/scope transports enter these slots. Session locks do not expire
while an HTTP call is still alive; connection loss releases them automatically.
"""
from contextlib import contextmanager
import hashlib
import time

from app.core.database import fetch_one
from app.llm.provider_quota import disable_wait
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.material_blocks.run_budget import estimate_tokens

CONCURRENCY = 4
FIXED_INPUT_LIMIT = 300_000
FIXED_ATTEMPT_LIMIT = 10


def fixed_preflight(frozen, snapshot, plan):
    """Seal actual first requests and reserve one admissible repair per page."""
    from app.services.check_items_contract import digest
    from app.services.packet_v2_capacity import validate_count

    repair_cap = frozen['capacity_contract']['input_budget']
    first = [validate_count(frozen, page['request']['messages'], page['request']['capacity_receipt'])
             for page in plan['pages']]
    receipt = dict(schema_version='packet-fixed-admission/v1', version_snapshot_hash=frozen['snapshot_hash'],
        coverage_hash=snapshot['snapshot_hash'], pages=first, blocked_hash=digest(plan['blocked_pairs']),
        repair_input_upper=repair_cap,
        estimated_input=sum(row['input_upper_tokens'] + repair_cap for row in first),
        estimated_calls=2 * len(first), input_limit=FIXED_INPUT_LIMIT, attempt_limit=FIXED_ATTEMPT_LIMIT)
    if (receipt['estimated_input'] > FIXED_INPUT_LIMIT or receipt['estimated_calls'] > FIXED_ATTEMPT_LIMIT
            or any(pair['code'] == 'packet_single_object_capacity_blocked' for pair in plan['blocked_pairs'])):
        raise ToolLoopBudgetExceeded('packet_fixed_preflight_capacity')
    return receipt


def fixed_attempt_block(options, pool, receipt, *, run_id, owner_run_id):
    """Called while holding the existing parent budget row lock."""
    from app.services.check_items_contract import digest

    frozen = options.get('_packet_execution') or {}
    if (run_id != owner_run_id or not frozen.get('fact_preparation', {}).get('calculation_plan')):
        return None
    plan = options.get('_packet_v2_plan') or {}
    admission = plan.get('fixed_admission') or {}
    if (plan.get('plan_hash') != digest({k: v for k, v in plan.items() if k != 'plan_hash'})
            or admission.get('schema_version') != 'packet-fixed-admission/v1'
            or admission.get('version_snapshot_hash') != frozen['snapshot_hash']
            or admission.get('coverage_hash') != plan.get('coverage_hash')
            or admission.get('blocked_hash') != plan.get('blocked_hash')
            or admission.get('input_limit') != FIXED_INPUT_LIMIT
            or admission.get('attempt_limit') != FIXED_ATTEMPT_LIMIT):
        raise ValueError('packet_fixed_admission_missing')
    charged = list(pool['packet_attempts'].values())
    used_input = sum(attempt['count_receipt']['input_upper_tokens'] for attempt in charged)
    if used_input + receipt['input_upper_tokens'] > admission['input_limit'] or len(charged) >= admission['attempt_limit']:
        return dict(reason='packet_fixed_attempt_capacity', input_used=used_input, attempts_used=len(charged),
            input_limit=admission['input_limit'], attempt_limit=admission['attempt_limit'])
    return None


def slot_key(index):
    return int.from_bytes(hashlib.sha256(f'per-check-packet:slot:{index}'.encode()).digest()[:8], 'big', signed=True)


@contextmanager
def transport_slot(conn, check=lambda: None):
    held = None
    try:
        while held is None:
            check()
            for index in range(CONCURRENCY):
                if fetch_one(conn, 'SELECT pg_try_advisory_lock(%s) AS acquired', (slot_key(index),))['acquired']:
                    held = index
                    break
            conn.commit()  # No idle read transaction during queuing or HTTP.
            if held is None:
                time.sleep(.05)
        check()
        conn.commit()  # Authority checks may open a new read transaction.
        with disable_wait():
            yield held
    finally:
        if held is not None:
            fetch_one(conn, 'SELECT pg_advisory_unlock(%s)', (slot_key(held),))
            conn.commit()


class PacketBudget(ToolLoopBudget):
    """No final ACK reserve. Logical rounds are persisted by the packet owner.

    Do not set finalizing: the transport uses that flag to disable retries.
    HTTP attempts, S/O/C and the parent clock remain independently enforced.
    """
    def __init__(self, parent):
        self.__dict__ = dict(parent.__dict__)
        self.reserve_seconds = 0
        self.finalizing = False
        self.input_observer = self.message_compactor = self.output_observer = None
        self.admission_check = None
        self.total_input = self.attempts = 0
        self.last_request = None  # Each packet is its own conversation.
        self.packet_v2_snapshot = self.packet_count_receipt = None
        if parent.max_attempts is not None:
            self.max_attempts = max(0, parent.max_attempts - parent.attempts)

    def admit(self, payload, *, input_reserved=False):
        # input_reserved: a transport retry of a request already counted in
        # total_input; it still passes the time, size and attempt guards.
        if self.admission_check is not None:
            self.admission_check()
        if self.remaining() <= 0:
            raise ToolLoopBudgetExceeded('time_cap')
        if self.packet_v2_snapshot is not None:
            from app.services.packet_v2_capacity import validate_count
            validate_count(self.packet_v2_snapshot, payload['messages'], self.packet_count_receipt)
        elif estimate_tokens(payload) > self.max_input:
            raise ToolLoopBudgetExceeded('input_cap')
        if self.max_attempts is not None and self.attempts >= self.max_attempts:
            raise ToolLoopBudgetExceeded('model_attempt_cap')
        if not input_reserved and self.max_total_input is not None and self.total_input + self.admission_tokens(payload) > self.max_total_input:
            raise ToolLoopBudgetExceeded('cumulative_input_cap')

    def reserve_attempt(self, payload, *, retry_reserved=None):
        if self.packet_v2_snapshot is None:
            return super().reserve_attempt(payload, retry_reserved=retry_reserved)
        self.admit(payload)
        self.attempts += 1
        tokens = self.packet_count_receipt['input_upper_tokens']
        self.total_input += tokens
        return tokens

    def admission_tokens(self, payload):
        if self.packet_v2_snapshot is not None:
            return self.packet_count_receipt['input_upper_tokens']
        return super().admission_tokens(payload)
