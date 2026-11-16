"""Encounter report: bounded declared-read reminders before a zero-read close."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
from app.services.material_blocks.skill_input import CONTRACT
from app.services.tool_runtime.registry import RuntimeToolSet
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.tool_authority import TOOL_RUNTIME_TOOLS_SCHEMA_VERSION
from tests.unit import test_record_skill_input as fixtures
from tests.unit.test_patient_record_material_blocks import INPUT, plan, declaration


class RecordSourceToolReminder(unittest.TestCase):
    def exercise(self, tool='patient_record_read_original', *, read=False, read_first=False, declared=True, available=True, prelude=()):
        fixture=fixtures.RecordSkillInputTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        seen=[]
        names=list(dict.fromkeys([*prelude,*([tool] if available else [])]))
        schemas=[dict(type='function',function=dict(name=name,parameters=dict(type='object',properties={}))) for name in names]
        executors={'patient_record_list_records':lambda a:fixture.dispatch('patient_record_list_records',a)}
        for name in names:
            executors[name]=lambda a,name=name:fixture.dispatch(name,a)
        tools=RuntimeToolSet(schemas=schemas,executors=executors)
        def model(messages, tools, **kwargs):
            seen.append(deepcopy(messages))
            if len(seen)<=len(prelude):
                name=prelude[len(seen)-1]
                args=dict(keywords=['合成']) if name=='patient_record_search' else {}
                return dict(content='',tool_calls=[dict(id=f'nav-{len(seen)}',type='function',function=dict(name=name,arguments=json.dumps(args)))])
            if read and len(seen)==len(prelude)+(1 if read_first else 2):
                args=dict(keywords=['合成']) if tool=='patient_record_search' else dict(page_no=1)
                return dict(content='',tool_calls=[dict(id='read',type='function',function=dict(name=tool,arguments=json.dumps(args)))])
            return dict(content=json.dumps(fixture.empty_report()))
        with TemporaryDirectory() as temp, ExitStack() as stack:
            root=Path(temp);cfg=SimpleNamespace(sandbox_image='test',sandbox_timeout_seconds=120,
                storage_root=str(root),sandbox_staged_dir=root,execution_budget_shadow_enabled=False)
            stack.enter_context(patch.object(runtime,'get_settings',return_value=cfg))
            stack.enter_context(patch.object(runtime,'stage_input_files',return_value=root))
            stack.enter_context(patch.object(runtime,'cleanup_staged_dir'))
            stack.enter_context(patch.object(runtime,'_persist_artifacts',side_effect=lambda _,__,a:a))
            stack.enter_context(patch.object(runtime,'_build_tool_runtime_tool_set',return_value=tools))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'))
            stack.enter_context(patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}))
            stack.enter_context(patch('app.services.common_result_exit_service.submission_input',return_value='合成病历输入'))
            stack.enter_context(patch.object(tasks,'_call_llm_with_tools',side_effect=model))
            context=replace(RunToolContext.from_run(run_id='run',user_id='owner',is_admin=True),encounter_context=fixture.context)
            version=dict(skill_version_id='new',runtime_mode='deep_agent',runtime_adapter='deep_agent',execution_protocol='tool_runtime_v1',
                input_schema=INPUT,output_schema={'result_contract':{'kind':'patient_record_report'}},
                skill_config_json={'record_reading_contract':CONTRACT,'material_plan':plan([declaration('record.diagnoses')])},
                tool_runtime_tools_json={'schema_version':TOOL_RUNTIME_TOOLS_SCHEMA_VERSION,'enabled_tools':list(dict.fromkeys([tool,*prelude])) if declared else []})
            result=runtime.run_tool_runtime_agent(run_id='run',system_prompt='核对病历',user_input='合成输入',
                bound_files=[],agent_policy={'max_steps':5},run_tool_context=context,version_meta=version)
        return result,seen,fixture.calls

    def reminders(self,result):
        return [s for s in result['trace']['steps'] if s.get('tool')=='patient_record_source_tool_reminder']

    def test_zero_tool_report_gets_one_reminder_then_reads(self):
        for tool in ('patient_record_read_original','patient_record_search'):
            with self.subTest(tool=tool):
                result,seen,calls=self.exercise(tool,read=True)
                self.assertEqual(len(self.reminders(result)),1)
                self.assertEqual(len(seen),3)
                self.assertIn('先用',seen[1][-1]['content'])
                self.assertTrue(any(name==tool for name,_ in calls))
                self.assertTrue(result['patient_record_report_active'])

    def test_ignored_reminder_and_unavailable_tool_are_each_bounded(self):
        for available in (True,False):
            with self.subTest(available=available):
                result,seen,_=self.exercise(available=available)
                self.assertEqual(len(self.reminders(result)),2 if available else 1)
                self.assertEqual(len(seen),3 if available else 2)
                self.assertIn('查不到',seen[1][-1]['content'])

    def test_undeclared_tools_and_non_read_tool_do_not_get_the_reminder(self):
        for tool,declared in [('patient_record_read_original',False),('record_finding',True)]:
            with self.subTest(tool=tool,declared=declared):
                result,seen,_=self.exercise(tool,declared=declared)
                self.assertEqual(self.reminders(result),[])
                self.assertEqual(len(seen),1)

    def test_model_that_already_read_is_not_reminded(self):
        result,seen,_=self.exercise(read=True,read_first=True)
        self.assertEqual(self.reminders(result),[])
        self.assertEqual(len(seen),2)

    def test_navigation_without_an_original_read_gets_bounded_reminders(self):
        navigation=('patient_record_overview','patient_record_search')
        for read in (True,False):
            with self.subTest(read_after_reminder=read):
                result,seen,calls=self.exercise(prelude=navigation,read=read)
                self.assertEqual(len(self.reminders(result)),1 if read else 2)
                self.assertIn('先读原文',seen[3][-1]['content'])
                self.assertEqual(len(seen),5)
                self.assertEqual(sum(name=='patient_record_read_original' for name,_ in calls),int(read))

    def test_navigation_followed_by_an_original_read_does_not_get_a_reminder(self):
        result,seen,_=self.exercise(prelude=('patient_record_overview',),read=True,read_first=True)
        self.assertEqual(self.reminders(result),[])
        self.assertEqual(len(seen),3)

    def test_navigation_only_declaration_keeps_the_existing_zero_tool_rule(self):
        result,seen,_=self.exercise(tool='patient_record_search',prelude=('patient_record_search',))
        self.assertEqual(self.reminders(result),[])
        self.assertEqual(len(seen),2)


if __name__=='__main__':
    unittest.main()
