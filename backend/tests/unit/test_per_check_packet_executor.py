from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import json
import unittest
from app.services import per_check_packet_service as packets
from app.services.packet_capacity import PacketBudget
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from tests.unit.test_per_check_packet_contract import version
from app.services.per_check_packet_contract import freeze_packet_version

class PacketExecutorTests(unittest.TestCase):
    def resource(self):
        frozen=freeze_packet_version(version(),run_id='r',content_hash='v')
        obj=dict(object_id='o',name='合成对象',sources=[])
        return packets.packet_resource(frozen,dict(snapshot_hash='parent',object_generation={}),obj,frozen['checks'][0],
            dict(originals=[],fields=[],gaps=[],windows=None))

    def test_payload_constant_when_unrelated_objects_and_checks_added(self):
        resource=self.resource()
        request=packets.messages(resource)
        frozen=freeze_packet_version(version(),run_id='r',content_hash='v')
        frozen['checks'].append(dict(frozen['checks'][0],check_id='other',instruction='不相关项'))
        again=packets.packet_resource(frozen,dict(snapshot_hash='changed',object_generation={}),resource['object'],frozen['checks'][0],resource['input'])
        self.assertEqual(request,packets.messages(again))
        self.assertNotIn('business_content',request[1]['content'])

    def test_two_logical_rounds_do_not_consume_final_reserve_or_disable_http_retry(self):
        parent=ToolLoopBudget(SimpleNamespace());parent.max_attempts=4;parent.max_total_input=100000
        budget=PacketBudget(parent)
        for _ in range(4): budget.reserve_attempt({'messages':[]})
        self.assertFalse(budget.finalizing)
        with self.assertRaises(ToolLoopBudgetExceeded):budget.reserve_attempt({'messages':[]})
        budget=PacketBudget(parent)
        checks=[]
        budget.admission_check=lambda:checks.append('admit')
        budget.reserve_attempt({'messages':[]});budget.reserve_attempt({'messages':[]})
        self.assertEqual(checks,['admit','admit'])
        self.assertIsNone(PacketBudget(budget).admission_check)

    def test_transport_retry_reuses_input_reservation_but_keeps_attempt_cap(self):
        parent=ToolLoopBudget(SimpleNamespace());parent.max_attempts=2;parent.max_total_input=100000
        budget=PacketBudget(parent)
        payload={'messages':[{'role':'user','content':'x'*400}]}
        reserved=budget.reserve_attempt(payload)
        total=budget.total_input
        self.assertEqual(budget.reserve_attempt(payload,retry_reserved=reserved),reserved)
        self.assertEqual((budget.attempts,budget.total_input),(2,total))
        with self.assertRaisesRegex(ToolLoopBudgetExceeded,'model_attempt_cap'):
            budget.reserve_attempt(payload,retry_reserved=reserved)

    def test_transport_retry_is_not_blocked_by_its_own_cumulative_reservation(self):
        parent=ToolLoopBudget(SimpleNamespace());parent.max_attempts=4
        payload={'messages':[{'role':'user','content':'x'*400}]}
        budget=PacketBudget(parent)
        reserved=budget.reserve_attempt(payload)
        budget.max_total_input=budget.total_input
        self.assertEqual(budget.reserve_attempt(payload,retry_reserved=reserved),reserved)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded,'cumulative_input_cap'):
            budget.reserve_attempt({'messages':[{'role':'user','content':'y'*400}]})

    def test_shape_rejects_multiple_rows_wrong_pair_and_extra_keys(self):
        resource=self.resource(); args=packets.example_submission(resource)
        response=lambda a:dict(tool_calls=[dict(function=dict(name='append_table_rows',arguments=json.dumps(a)))])
        self.assertEqual(packets.parse(response(args),resource),args)
        for bad in (dict(args,rows=args['rows']*2),dict(args,start_row=1),dict(args,extra=True)):
            with self.assertRaises(ValueError):packets.parse(response(bad),resource)
        args['rows'][0]['cells']['object_id']='foreign'
        with self.assertRaises(ValueError):packets.parse(response(args),resource)

    def test_correction_does_not_carry_failed_answer_or_patient_values(self):
        resource=self.resource()
        request=packets.messages(resource,dict(code='packet_shape',fields=['rows']))
        self.assertEqual(len(request),3)
        self.assertEqual(request[:2],packets.messages(resource))
        self.assertNotIn('previous_submission',json.dumps(request))

    def test_capacity_keeps_original_deadline_and_input_output_caps(self):
        parent=ToolLoopBudget(SimpleNamespace());parent.max_input=30;parent.max_output=2
        parent.max_seconds=0
        budget=PacketBudget(parent)
        self.assertEqual(budget.max_input,30);self.assertEqual(budget.max_output,2)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded,'time_cap'):budget.reserve_attempt({})
