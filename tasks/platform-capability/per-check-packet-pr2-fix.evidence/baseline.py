"""Read-only HEAD implementations versus new synthetic regression cases."""
import subprocess, unittest
from tests.support import test_env  # noqa: F401
from app.services import per_check_packet_service, per_check_packet_input, per_object_scope_service
for module in [per_check_packet_service,per_check_packet_input,per_object_scope_service]:
    source=subprocess.check_output(['git','show','HEAD:'+module.__file__.split('/yxdp2-wt-packfix/')[1]],text=True)
    exec(compile(source,module.__file__,'exec'),module.__dict__)
suite=unittest.defaultTestLoader.loadTestsFromName('tests.unit.test_per_check_packet_shape_object_basis')
result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
