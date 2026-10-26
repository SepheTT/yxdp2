-- Run during deployment, after a backup and after old evaluation code is removed.
-- Intentionally no CASCADE: an unexpected remaining dependency must stop cleanup.
BEGIN;
DROP TABLE IF EXISTS skill_eval_feedback;
DROP TABLE IF EXISTS skill_eval_gradings;
DROP TABLE IF EXISTS skill_eval_runs;
DROP TABLE IF EXISTS skill_eval_iterations;
DROP TABLE IF EXISTS skill_eval_cases;
COMMIT;
