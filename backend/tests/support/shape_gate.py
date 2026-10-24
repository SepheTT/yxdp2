"""For tests of compile mechanics written before the result-shape gate: lift only that gate."""
from unittest.mock import patch


def lift_shape_gate(test):
    patcher = patch('app.services.authoring_form_compile_service.shape_gate_errors', return_value=[])
    patcher.start()
    test.addCleanup(patcher.stop)
