"""Standards uses the real runner and a single loopback model endpoint."""
import json
import subprocess
import sys

import pytest

from fakes import FakeResponses, call, make_session, run_runner, say
from freehand.runtime.agent import Agent
from freehand.runtime.efficiency import BudgetReached, Ledger

RULE = 'A change in behaviour comes with a test.'


def init_repo(work):
    (work / '.gitignore').write_text('__pycache__/\n.pytest_cache/\n')
    (work / 'AGENTS.md').write_text(RULE + '\n')
    (work / 'test_code.py').write_text('from values import VALUE\n\ndef test_code():\n    assert VALUE == 2\n')
    (work / 'values.py').write_text('VALUE = 1\n')
    for args in (['init', '-q'], ['add', '.'], ['-c', 'user.name=Mock', '-c', 'user.email=mock@example.org',
                                               'commit', '-qm', 'baseline']):
        subprocess.run(['git', *args], cwd=work, check=True)


def verdict(state, line='+VALUE = 2'):
    return say(json.dumps({'status': state, 'summary': 'Checked the value and its test.', 'checks': [
        {'path': 'values.py', 'diff_line': line, 'guide': 'AGENTS.md', 'rule': RULE,
         'assessment': 'Checked the assignment and the provided test results.'}]}))


@pytest.mark.parametrize('case, code, expected, reviewed', [
    ('passed', 0, 'passed', True), ('changes needed', 1, 'changes needed', True),
    ('fake citation', 1, 'pending', True), ('no test', 1, 'pending', True),
    ('failure', 1, 'pending', True), ('question', 0, 'not applicable', False),
    ('limit', 1, 'pending', False), ('max turns', 1, 'pending', False),
])
def test_runner_closes_with_at_most_one_standards_call(tmp_path, case, code, expected, reviewed):
    steps = [[say('Answer only; no edits.')]] if case == 'question' else [
        [call('bash', 1, command="printf 'VALUE = 2\\n' > values.py")]]
    if case not in ('question', 'no test', 'limit', 'max turns'):
        steps.append([call('bash', 2, command=f'{sys.executable} -m pytest -q test_code.py')])
    if case != 'question':
        steps.append([say('Done; tests passed.')])
    if reviewed:
        steps.append([say('Malformed review')] if case == 'failure' else
                     [verdict('changes needed' if case == 'changes needed' else 'passed',
                              '+invented line' if case == 'fake citation' else '+VALUE = 2')])
    fake = FakeResponses(steps)
    try:
        root = make_session(tmp_path, fake.url, lab_efficiency=True, max_turns=2 if case == 'max turns' else 20)
        init_repo(tmp_path / 'work')
        agent = Agent(root)
        agent.load_config()
        lab = agent.lab
        lab.configure('spec', 'changes needed')
        if case == 'limit':
            lab.configure('mode', '15')
            for _ in range(12):
                lab.dispatch('delegated')
        result = run_runner(root)
        assert result.returncode == code, result.stderr
        state = lab.snapshot()
        assert state['standards'] == expected, state.get('standards_report')
        assert state['spec'] == 'changes needed'
        assert state['calls'].get('standards', 0) == int(reviewed)
        assert len(fake.requests) == len(steps)
        assert state['usage_reports'] == len(steps)
        if reviewed:
            request = fake.requests[-1]
            assert request['model'] == fake.requests[0]['model']
            assert not request.get('tools')
            assert 'Standards axis' in request['instructions']
            evidence = json.loads(request['input'][0]['content'][0]['text'])
            assert '+VALUE = 2' in evidence['diff']['values.py'] and RULE in evidence['guides']['AGENTS.md']
        if code == 0 and reviewed:
            assert 'Standards review passed' in (root / 'log' / 'result.md').read_text()
    finally:
        fake.close()


def test_standards_spends_reserve_without_reopening_budget(tmp_path):
    lab = Ledger(tmp_path / 'ledger.json')
    lab.classify('short')
    for _ in range(58):
        lab.dispatch('main')
    with pytest.raises(BudgetReached):
        lab.dispatch('suggestion')
    assert lab.dispatch('standards') == 59
    with pytest.raises(BudgetReached):
        lab.dispatch('standards')
    assert lab.dispatch('main') == 60
    assert lab.review('passed', 'report')[0] == 'pending'
    with pytest.raises(ValueError):
        lab.configure('standards', 'passed')
