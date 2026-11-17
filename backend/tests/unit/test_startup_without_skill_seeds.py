import unittest
from unittest.mock import MagicMock, patch
from app.services import bootstrap, seed_skill_policy

class StartupWithoutSkillSeedsTests(unittest.TestCase):
    def test_existing_administrator_startup_performs_no_writes(self):
        with patch.object(bootstrap,'fetch_one',return_value={'cnt':1}), patch.object(bootstrap,'_seed_initial_admin') as admin:
            bootstrap.ensure_seed_data(MagicMock())
        admin.assert_not_called()

    def test_empty_install_still_creates_administrator(self):
        conn=MagicMock()
        with patch.object(bootstrap,'fetch_one',return_value={'cnt':0}), \
             patch.object(bootstrap,'get_settings',return_value=object()) as settings, \
             patch.object(bootstrap,'_seed_initial_admin') as admin:
            bootstrap.ensure_seed_data(conn)
            admin.assert_called_once_with(conn,settings.return_value)

    def test_no_seed_owns_any_skill_lifecycle(self):
        self.assertIsNone(seed_skill_policy.seed_policy('sample-case-chart-qc-v1'))
        self.assertIsNone(seed_skill_policy.seed_policy('default-agent'))
