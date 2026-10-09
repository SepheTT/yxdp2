"""Run the new regression against the exact HEAD functions, without file edits."""
import ast, subprocess, unittest
import backend.tests  # Bootstrap before any app import.
from app.services import document_retrieval_gateway as gateway
from app.services import agent_controlled_excerpt_tool_service as tool
for module, path, name in [(gateway, 'backend/app/services/document_retrieval_gateway.py', 'discover_canonical_documents_literal'),
                           (tool, 'backend/app/services/agent_controlled_excerpt_tool_service.py', '_find_knowledge_base_units')]:
    source = subprocess.check_output(['git', 'show', 'HEAD:'+path], text=True)
    definition = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[definition], type_ignores=[]), '<HEAD frozen function>', 'exec'), module.__dict__)
suite = unittest.defaultTestLoader.loadTestsFromName('backend.tests.unit.test_deep_retrieval_find_relevance.FindRelevanceTests')
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
