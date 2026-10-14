"""Strict acceptance of one Node test invocation, using spec or TAP output."""
import re


def assert_node_tests_passed(case, result, *, expected_names=()):
    output = re.sub(r'\x1b\[[0-9;]*m', '', result.stdout)
    diagnostic = output + result.stderr
    case.assertEqual(result.returncode, 0, diagnostic)
    counts = {}
    for key, value in re.findall(
        r'^(?:#|ℹ) (tests|pass|fail|cancelled|skipped|todo) (\d+)\s*$',
        output, re.MULTILINE,
    ):
        case.assertNotIn(key, counts, diagnostic)
        counts[key] = int(value)
    case.assertEqual(set(counts), {'tests', 'pass', 'fail', 'cancelled', 'skipped', 'todo'}, diagnostic)
    case.assertGreater(counts['tests'], 0, diagnostic)
    case.assertEqual(counts['pass'], counts['tests'], diagnostic)
    for key in ('fail', 'cancelled', 'skipped', 'todo'):
        case.assertEqual(counts[key], 0, diagnostic)
    names = set()
    for line in output.splitlines():
        match = re.match(r'^\s*✔ (.+?)(?: \([\d.]+m?s\))?$', line)
        if match:
            names.add(match[1])
        match = re.match(r'^\s*ok \d+ - (.+)$', line)
        if match and not re.search(r'\s+#\s*(?:SKIP|TODO)\b', match[1], re.IGNORECASE):
            names.add(match[1])
    for name in expected_names:
        case.assertIn(name, names, diagnostic)
    return counts
