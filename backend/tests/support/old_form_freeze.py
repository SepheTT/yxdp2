"""Lift the batch-3 old-way draft freeze for tests of shared form machinery.

Since retirement batch 3 every draft made outside 新建技能 is read-only, and the old
form write routes are gone. The compile, assist, questionnaire and bridge services behind
them are still reached by 新建技能 through its internal workspace sources; these tests keep
exercising that shared machinery through a plain saved draft. Retirement itself is asserted
by the workspace contract suite, which never lifts the freeze.
"""
from unittest.mock import patch


def lift_old_form_freeze(test):
    if not getattr(test, 'OLD_FORM_FREEZE_ASSERTED', False):
        patcher = patch('app.services.authoring_form_service._retired_adapter', return_value=None)
        patcher.start()
        test.addCleanup(patcher.stop)
        test.old_form_freeze = patcher


def keep_old_form_freeze(test):
    """For a test inside a lifted class that asserts the retirement itself."""
    patcher = getattr(test, 'old_form_freeze', None)
    if patcher is not None:
        patcher.stop()
        test.old_form_freeze = None
