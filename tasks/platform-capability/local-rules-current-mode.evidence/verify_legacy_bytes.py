"""Task-only frozen-base byte comparison; no git writes or live model calls."""
from tests.support import test_env  # noqa: F401
import unittest,json
from tests.unit import test_table_check_items as table_tests
version=table_tests.version
class LegacyBytes(unittest.TestCase):
    def test_legacy_declaration_prompt_snapshot_floor_and_render_match_base_bytes(self):
        import subprocess, types
        from pathlib import Path
        from app.services import check_items_contract as current, evidence_floor_service as floor
        root=Path.cwd()
        base='87248500b763178d9f808795e702827281d7859d'
        def old_module(file):
            raw=subprocess.run(['git','show',base+':backend/app/services/'+file+'.py'],cwd=root,capture_output=True,check=True).stdout
            module=types.ModuleType('frozen_base_'+file);exec(compile(raw,file,'exec'),module.__dict__)
            return module
        old=old_module('check_items_contract');old_floor=old_module('evidence_floor_service')
        v=version();before=old.declaration(v);after=current.declaration(v)
        encode=lambda x:json.dumps(x,ensure_ascii=False,sort_keys=True).encode()
        self.assertEqual(encode(before),encode(after));self.assertEqual(old.item_prompt(before).encode(),current.item_prompt(after).encode())
        objects={'o':dict(name='合成药',source_role='table',sources=[])};kwargs=dict(complete=True,generation={'input_hash':'h'},context={'table_ref':{},'general_run_id':'r'},version_id='v')
        self.assertEqual(encode(old.freeze(before,objects,**kwargs)),encode(current.freeze(after,objects,**kwargs)))
        t=table_tests.TableItems();t.setUp()
        for code in current.CODES:
            draft=t.row(code=code)['cells'];basis=[dict(role='object_original',quote='合成原文')]
            self.assertEqual(encode(old_floor.qualify_item(draft,before['checks'][0],basis)),encode(floor.qualify_item(draft,after['checks'][0],basis)))
        t.append([t.row(),t.row('c1'),t.row('c2')]);report=t.finish()['output_object']
        self.assertEqual(old.render(report).encode(),current.render(report).encode())

if __name__=='__main__':unittest.main(verbosity=2)
