#!/usr/bin/env bash
set -euo pipefail
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-nomatch
python3 - <<'COMMIT_PY'
import hashlib
import subprocess
from pathlib import Path

EXPECTED = {'agent-runtime/src/providers/yxdp-python-tool-gateway.ts': '0f4d0db1578f733a4a8a8b32ea8973bd737d0bcce50e66e557b31b6c07b95f0c', 'agent-runtime/src/runtime/agent-runtime.ts': '197c4d0f5dd562c3e5e2b841f897217475ae0d405b84b64e1aa10d0eef35501f', 'agent-runtime/src/runtime/default-agent-local-tools.ts': '3fc5cc849c5d60c6b0a75f6d16b3c907a9415402bff821f8e3ebd3f8b4fdb501', 'agent-runtime/src/test/material-prepare-tools.test.ts': '85d89e0e30e3611cf944c6aaaa24ea14d810141767efbbc71cd8c975ae22fd16', 'backend/app/api/internal/agent_runtime.py': 'fe629fc5883f0a4dafcf43d35d7a624006208509d22093f9ef08c4fc4cce663c', 'backend/app/api/v1/chat.py': 'e67b56c58f496e6189fa2b194d0446a218e0ed9254ccbac8f5db85370760ef65', 'backend/app/services/agent_default_finalizer_service.py': '89957ba89966cd42a9bc80ae408ddb47e6c0de0a63f3174e56f013667aac20f2', 'backend/app/services/agent_default_tool_executor_service.py': 'a21b2878efcb80aa339a9cde9a360b89d54119fe04c1d5f572e4f2a313ed63f1', 'backend/app/services/agent_default_tool_spec_service.py': 'deb23646cc9dc7bde1db56d2ddc1eb59da899b83bd274742847ae1f255fa9c4b', 'backend/app/services/agent_material_prepare_policy.py': '84b6b9186bd19b12ba1ce6110f204e3358612a7f63ab113b60a2b1113d33976c', 'backend/app/services/agent_runtime_chat_adapter.py': 'a01345cd426c1f7fc2b65424694754f5d02d9958292dce6b2849dc08aace60f4', 'backend/app/services/agent_runtime_phase6_host_service.py': '8e602b2bcf6b765fa4fc2a5050264c170a009ed651d82434ddf219c35d40a905', 'backend/app/services/tool_runtime/orchestration_tools.py': '3b7e13f19668993d19300b0a5ca1b1c61b8868e50f61aa7b599c4afb323813d5', 'backend/app/services/tool_runtime/registry.py': 'b0f2ae934e922737c9fbb7d287148d673037e02714629800a385274df2eafcec', 'backend/tests/integration/test_agent_runtime_phase6_pg.py': '874ad89834a868dd9d9b8a93a1ef2b0797b332a3cc75e5730378419785821a91', 'backend/tests/unit/test_chat_material_prepare.py': 'be944768cb36fbec02bfb72303f178441a52c0ba3d602dbcf6fa62a272cf8042', 'frontend/src/components/chat/ChatView.recommendations.dom.test.tsx': '75c5d176b616dfe1aa4181f6630130b6afc67a5f2a7055187b20d49b3bd98ab3', 'frontend/src/components/chat/SkillRecommendationCards.dom.test.tsx': '48bb2c52b89f8cc7f5bed2ff1ed6d255a75a5000a7dbb99a8c75c4c40556f98c', 'frontend/src/components/chat/SkillRecommendationCards.tsx': 'fd572f0d4224cf5b68bed6777541c52e6e246bad8f0c50f482d9c8c140a850ef', 'frontend/src/components/chat/agentActivity.ts': '65a31cd42975aede6a1d39f481bce903e448410ee3fd6f626b5e18d50a3bf06b', 'tasks/chat-composer-redesign-2026-11-06/no-match-fix-report.md': '83f53f1b995b0f3fb2bd02d45dfb5ed3ce4cb93c2f6ea1ef0f6526041d57ec1a'}
SCRIPT = 'tasks/chat-composer-redesign-2026-11-06/finish-no-match-commit.sh'

def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()

if git('branch', '--show-current') != 'fix/composer-no-match':
    raise SystemExit('Wrong branch; nothing staged or committed.')
if git('rev-parse', 'HEAD') != git('rev-parse', '2548c2472^{commit}'):
    raise SystemExit('HEAD changed; review before committing.')
for name, expected in EXPECTED.items():
    if hashlib.sha256(Path(name).read_bytes()).hexdigest() != expected:
        raise SystemExit('File changed after verification: ' + name)
paths = [*EXPECTED, SCRIPT]
staged = set(git('diff', '--cached', '--name-only').splitlines())
if staged - set(paths):
    raise SystemExit('Unrelated staged files; nothing changed: ' + repr(sorted(staged - set(paths))))
subprocess.run(['git', 'add', '--', *paths], check=True)
subprocess.run(['git', 'diff', '--cached', '--check'], check=True)
message = """fix: close material preparation when no skills match

End complete empty discovery with a durable no-match selection and fixed Host copy.
Restrict material preparation to discovery/selection at model, Host and tool boundaries.
Reuse recommendation rendering and verify PostgreSQL persistence and history recovery.

Validation: backend 241/241 (69 PostgreSQL), frontend 32/32, agent-runtime 103/103; both tsc checks pass.
Claude-Session: https://claude.ai/code/session_01JzGGBY7bYRDihkgFmKJPfW
"""
subprocess.run(['git', 'commit', '--file=-'], input=message, text=True, check=True)
print(git('log', '-1', '--format=%H%n%B'))
COMMIT_PY
