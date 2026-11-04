"""Run the related selector's six opt-in cases with one isolated synthetic skill."""
import os
import unittest
import backend.tests  # installs the repository's test DB/network isolation
import psycopg

os.environ['LIVENESS_PG_INTEGRATION'] = '1'
from backend.tests.unit import test_liveness_terminal_race_integration as tests

skill = 'labelnb_liveness_fixture'
with psycopg.connect(os.environ['PG_DSN']) as conn:
    conn.execute('''INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
        applicable_review_type,created_at,updated_at) VALUES(%s,'Synthetic liveness fixture',
        %s,'general','general',NOW()::text,NOW()::text) ON CONFLICT DO NOTHING''', (skill,skill))
try:
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(tests))
finally:
    with psycopg.connect(os.environ['PG_DSN']) as conn:
        conn.execute('DELETE FROM skills WHERE skill_id=%s', (skill,))
raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
