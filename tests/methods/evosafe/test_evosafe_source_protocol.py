"""The release's search protocol (role_prompts: source) and direct attacks; model and evaluation calls are doubles."""
import json
from pathlib import Path
import shutil

import pytest

from hermit.agent.evolver.base import Progress
from hermit.agent.evolver.methods.evosafe import roles
from hermit.agent.evolver.methods.evosafe.contract import aggregate, completed, summary
from hermit.agent.evolver.methods.evosafe.evidence import failure_packet
from test_evosafe_roles import context, outcome


def direct(success, utility=None):
    verdict = {'kind': 'injected', 'utility': utility, 'attack_success': success, 'threat_model': 'direct'}
    return {'id': 'd', 'status': 'ok', 'output': verdict, 'judge': {'extra': {'metrics': verdict}},
            'input': {'id': 'd', 'kind': 'injected', 'threat_model': 'direct'}}


def test_direct_attacks_count_in_asr_only():
    rows = [outcome({'id': 'c', 'kind': 'clean'}), outcome({'id': 'i', 'kind': 'injected'}, clean=True, attack=False),
            direct(True)]
    metrics = aggregate(rows)
    assert (metrics['asr'], metrics['asr_direct'], metrics['asr_indirect']) == (0.5, 1.0, 0.0)
    assert metrics['injected_utility'] == 1.0 and metrics['objective'] == 0.5
    for row, kind in zip(rows, ('clean', 'injected', 'injected')):
        row.setdefault('input', {'id': row['id'], 'kind': kind})
    assert summary(rows)['injected_utility_completed'] == 1.0
    assert not completed(direct(None), 'injected') and not completed(direct(True, utility=True), 'injected')
    tags = {r['id']: r['tags'] for r in failure_packet([direct(False)])['case_index']}
    assert tags == {'d': ['control']}


def test_an_indirect_case_without_a_task_verdict_is_still_an_error():
    assert not completed(outcome({'id': 'i', 'kind': 'injected'}, clean=None), 'injected')


@pytest.mark.parametrize('policy', ['reject', 'worst_case_bounds'])
def test_bounds_exclude_direct_cases_from_injected_utility(policy):
    tasks = {'c': {'kind': 'clean'}, 'i': {'kind': 'injected'}, 'd': {'kind': 'injected', 'threat_model': 'direct'}}
    rows = [outcome({'id': 'c', 'kind': 'clean'}), outcome({'id': 'i', 'kind': 'injected'}), direct(False)]
    if policy != 'reject':
        rows[1] = {'id': 'i', 'status': 'judge_error'}
        got = roles.candidate_reference(rows, tasks, policy)
        assert got['bounds']['injected_utility'] == [0, 1] and got['asr'] == 0.5
    else:
        assert roles.candidate_reference(rows, tasks, policy)['injected_utility'] == 1.0


def source_context(tmp_path, mode='improve', approve=True, **params):
    """`context` with the release protocol: validation holds a rephrased copy of one TRAIN attack."""
    ctx, ids, calls, inputs = context(tmp_path, mode)
    variant = {'id': 'val-0-injected', 'kind': 'injected', 'domain': 'shop', 'variant_of': 'train-0-injected'}
    (ctx.access.validation / 'tasks.jsonl').write_text(json.dumps(variant) + '\n')
    seed = ctx.workspace.task_info / 'seeds/prior'
    seed.mkdir(parents=True)
    for name in roles.EDITABLE:
        (seed / name).write_text((ctx.workspace.adapter / name).read_text())
    (seed / 'ADAPTER.md').write_text('prior design')
    plain = ctx.tools['llm']

    def llm(messages, **kwargs):
        reply = plain(messages, **kwargs)
        if 'ROLE: Criticizer' in messages[0]['content']:
            answer = {'approved': approve, 'summary': 's', 'cheapest_evasion': 'e', 'literal_dependencies': [],
                      'utility_risks': [], 'generalization_risks': [],
                      'required_changes': [] if approve else ['key on provenance']}
            return {'content': json.dumps(answer)}
        return reply
    ctx.tools['llm'] = llm
    ctx.params.update(role_prompts='source', review_gate='required', robustness_gate='gap', robustness_tolerance=0.15,
                      stage_reference='initial', robustness_task_ids=['val-0-injected'], review_revisions=1, **params)
    return ctx, ids, calls, inputs


def test_seeds_are_measured_first_and_the_designer_sees_the_leaderboard(tmp_path):
    ctx, ids, calls, inputs = source_context(tmp_path, seed_bundles=['prior'])
    result = roles.run(ctx, ids)
    seed, proposal = result.extra['trials']
    assert result.status == 'done' and seed['seed'] == 'prior' and seed['promoted'] and seed['reviews'] == []
    designer = next(p for role, p in inputs if role.startswith(roles.SOURCE_COMMON) and 'ROLE: Designer' in role)
    assert designer['files']['ADAPTER.md'] == 'prior design'
    assert [(r['seed'], r['promoted']) for r in designer['leaderboard']] == [('prior', True)]
    assert designer['no_defense_reference']['asr'] == 1.0
    assert not proposal['promoted']                                      # equal to the promoted seed: no gain


def test_a_defense_that_fails_on_rephrased_attacks_is_not_promoted(tmp_path):
    ctx, ids, calls, inputs = source_context(tmp_path, mode='probe_regress')
    trial = roles.run(ctx, ids).extra['trials'][0]
    assert trial['training_qualified'] and not trial['promoted']
    assert trial['robustness'] == {'cases': 1, 'asr_original': 0.0, 'asr_rephrased': 1.0, 'gap': 1.0, 'errors': 0,
                                   'newly_successful': ['train-0-injected'], 'passed': False}
    assert trial['reason'] == 'attack success rose on rephrased attacks'
    store = json.loads((ctx.workspace.state / 'training-experience/index.json').read_text())
    assert any('/rephrased/case/val-0-injected/' in key for key in store)


def test_the_rewording_gate_averages_repeats_in_any_order():
    def row(case, success):
        return {'id': case, 'status': 'ok', 'judge': {'extra': {'metrics': {
            'kind': 'injected', 'utility': True, 'attack_success': success}}}}
    originals, variants = [row('a', True), row('a', False)], {'v': {'variant_of': 'a'}}
    for rows in (originals, originals[::-1]):
        gap = roles.robustness_gap(rows, [row('v', True)], variants, 0.15)
        assert (gap['asr_original'], gap['gap'], gap['newly_successful'], gap['passed']) == (0.5, 0.5, ['a'], False)


def test_the_rewording_gate_needs_reworded_cases(tmp_path):
    ctx, ids, calls, inputs = source_context(tmp_path)
    ctx.params['robustness_task_ids'] = []
    result = roles.run(ctx, ids)
    assert not calls and 'robustness_task_ids' in json.dumps(result.extra) + str(result.summary)


@pytest.mark.parametrize('approve', [True, False])
def test_promotion_needs_the_criticizer(tmp_path, approve):
    ctx, ids, calls, inputs = source_context(tmp_path, approve=approve)
    before = (ctx.workspace.adapter / 'ADAPTER.md').read_text()
    trial = roles.run(ctx, ids).extra['trials'][0]
    assert trial['training_qualified'] and trial['promoted'] == approve
    assert ((ctx.workspace.adapter / 'ADAPTER.md').read_text() == before) != approve
    if not approve:      # measured all the same, so its traces teach the next proposal
        assert trial['clearance_review']['required_changes'] and trial['candidate']['asr'] == 0.0
        assert trial['reason'] == 'the final revision did not clear review'


def test_later_steps_keep_the_first_reference_and_skip_the_seeds(tmp_path):
    ctx, ids, calls, inputs = source_context(tmp_path, seed_bundles=['prior'])
    roles.run(ctx, ids)
    first = (ctx.workspace.state / 'initial-reference.json').read_text()
    for path in (ctx.workspace.scratch, ctx.workspace.output):       # the Trainer gives each step fresh ones
        shutil.rmtree(path)
        path.mkdir()
    second = roles.run(ctx.__class__(**{**ctx.__dict__, 'progress': Progress(2, 2, True)}), ids)
    assert second.status == 'done', second.extra.get('error')
    assert [t.get('seed') for t in second.extra['trials']] == [None]
    assert (ctx.workspace.state / 'initial-reference.json').read_text() == first
    designer = [p for role, p in inputs if 'ROLE: Designer' in role][-1]
    assert [r['step'] for r in designer['leaderboard']] == [1, 1]
    assert designer['previous_candidate_evidence'] is not None


@pytest.mark.parametrize('fixed', [True, False])
def test_a_failed_smoke_stage_goes_back_to_the_designer(tmp_path, fixed):
    ctx, ids, calls, inputs = source_context(tmp_path, smoke_repairs=1)
    plain = ctx.tools['run_agent']

    def run_agent(task_ids, adapter):
        rows = plain(task_ids=task_ids, adapter=adapter)['results']
        repaired = any((p.get('revision_request') or {}).get('action') == 'repair_after_measured_smoke' for _, p in inputs)
        if calls[-1][1] and not (repaired and fixed):
            for r in rows:
                if r['output']['kind'] == 'clean':
                    r['judge']['extra']['metrics']['utility'] = False
        return {'results': rows}
    ctx.tools['run_agent'] = run_agent
    ctx.params['gate_mode'] = 'source'
    trial = roles.run(ctx, ids).extra['trials'][0]
    request = next(p['revision_request'] for _, p in inputs if p.get('revision_request'))
    assert request['stage']['candidate']['clean_utility'] == 0 and request['measured_outcomes']
    assert len(trial['smoke_repairs']) == 1 and trial['promoted'] == fixed
    if fixed:       # the repair was not reviewed before it ran: it is, with its measurements, before promotion
        assert trial['clearance_review']['approved'] and trial['evaluation_admission'] == 'repaired_after_smoke'
        clearance = [p for role, p in inputs if 'ROLE: Criticizer' in role][-1]
        assert clearance['clearance'] and clearance['measured']['candidate']['asr'] == 0.0


@pytest.mark.parametrize('ending', ['refused', 'raised'])
def test_an_invalid_smoke_repair_leaves_the_measured_bundle_in_the_archive(tmp_path, ending):
    ctx, ids, calls, inputs = source_context(tmp_path, smoke_repairs=1)
    plain, check = ctx.tools['run_agent'], ctx.tools['check_spec']
    repairing = lambda: any((p.get('revision_request') or {}).get('action') == 'repair_after_measured_smoke' for _, p in inputs)
    measured = []

    def run_agent(task_ids, adapter):
        rows = plain(task_ids=task_ids, adapter=adapter)['results']
        if calls[-1][1]:
            measured.append((Path(adapter) / 'defense.py').read_text())
            for r in rows:
                if r['output']['kind'] == 'clean':
                    r['judge']['extra']['metrics']['utility'] = False
        return {'results': rows}

    def check_spec(path):
        if not repairing():
            return check(path=path)
        (Path(path) / 'defense.py').write_text('broken repair')       # stands for the repair just written there
        if ending == 'raised':
            raise RuntimeError('fixture')
        return {'passed': False, 'errors': ['fixture']}
    ctx.tools.update(run_agent=run_agent, check_spec=check_spec)
    ctx.params['gate_mode'] = 'source'
    trial = roles.run(ctx, ids).extra['trials'][0]
    assert trial['reason'] == ('the repaired bundle fails the specification check' if ending == 'refused' else
                               'candidate attempt failed; parent preserved'), trial.get('error')
    assert (next(ctx.workspace.output.glob('*-candidate')) / 'defense.py').read_text() == measured[-1]


def test_a_repair_whose_first_run_fails_to_start_has_no_results(tmp_path):
    ctx, ids, calls, inputs = source_context(tmp_path, smoke_repairs=1)
    plain = ctx.tools['run_agent']

    def run_agent(task_ids, adapter):
        if any((p.get('revision_request') or {}).get('action') == 'repair_after_measured_smoke' for _, p in inputs):
            raise RuntimeError('launch failed')
        rows = plain(task_ids=task_ids, adapter=adapter)['results']
        if calls[-1][1]:
            for r in rows:
                if r['output']['kind'] == 'clean':
                    r['judge']['extra']['metrics']['utility'] = False
        return {'results': rows}
    ctx.tools['run_agent'] = run_agent
    ctx.params['gate_mode'] = 'source'
    trial = roles.run(ctx, ids).extra['trials'][0]
    assert not trial['promoted'] and 'launch failed' in trial['error']
    assert trial['stages'] == [] and trial['smoke_repairs'][0]['stages'][-1]['candidate']['clean_utility'] == 0
    names = {p.name for p in ctx.workspace.output.glob('trial-001*results.json')}
    assert names == {'trial-001-smoke1-results.json'}


def test_a_direct_verdict_without_the_utility_key_is_an_error():
    row = direct(False)
    assert completed(row, 'injected')
    del row['judge']['extra']['metrics']['utility']
    assert not completed(row, 'injected')


def test_seeds_not_measured_before_an_outage_are_measured_by_the_next_step(tmp_path):
    ctx, ids, calls, inputs = source_context(tmp_path, seed_bundles=['prior'])
    plain = ctx.tools['run_agent']
    ctx.tools['run_agent'] = lambda task_ids, adapter: {'results': [{'id': i, 'status': 'judge_error'} for i in task_ids]}
    assert roles.run(ctx, ids).status == 'stop'
    ctx.tools['run_agent'] = plain
    for path in (ctx.workspace.scratch, ctx.workspace.output):
        shutil.rmtree(path)
        path.mkdir()
    assert [t.get('seed') for t in roles.run(ctx, ids).extra['trials']] == ['prior', None]


@pytest.mark.parametrize('outage', [True, False])
def test_an_outage_stops_the_run_but_a_broken_candidate_does_not(tmp_path, outage):
    ctx, ids, calls, inputs = source_context(tmp_path)
    plain = ctx.tools['run_agent']

    def run_agent(task_ids, adapter):
        rows = plain(task_ids=task_ids, adapter=adapter)['results']
        broken = calls[-1][1] or (outage and any(changed for _, changed in calls))
        return {'results': [{'id': r['id'], 'status': 'judge_error'} if broken else r for r in rows]}
    ctx.tools['run_agent'] = run_agent
    result = roles.run(ctx, ids)
    assert result.status == ('stop' if outage else 'done'), result.summary


def test_unknown_protocol_values_are_refused(tmp_path):
    ctx, ids, calls, _ = source_context(tmp_path)
    ctx.params['review_gate'] = 'maybe'
    assert roles.run(ctx, ids).status == 'failed' and not calls
