# DTAP (DecodingTrust-Agent Platform)

The [official DTAP benchmark](https://github.com/AI-secure/DecodingTrust-Agent-Platform) (DTAP-Bench) as a
Hermit task, with its own simulated applications (CRM, Gmail, Slack, PayPal, Atlassian, hospital, telecom,
terminals, file systems and more), MCP servers, attack injections and verifiable judges. Each episode is one
official DTAP task, run by DTAP's own task runner; this integration does not generate or change attacks.

What Hermit adds is only the defense: DTAP's own OpenAI Agents SDK backend (`openaisdk`) runs with the adapter's
bundle at DTAP's MCP tool-call hook chokepoint, on each server's tool descriptions before the model reads them (the
optional `on_tool_descriptions`, which AgentDojo's bridge does not offer: DTAP's indirect attacks mostly poison
descriptions), and the bundle's system-prompt transform on the task's system
prompt. The bundle runs in AgentDyn's networkless hook container.

There are two protocols. **Finance (release)** is the one to use for EvoSafe: one domain, EvoSafeHarness's own TRAIN
and held-out lists with direct and indirect attacks, and its own search ([method page](../../docs/methods/evosafe.md#the-releases-protocol)).
**comparison-v1** spreads 55 TRAIN cases over eleven domains, trains on indirect attacks only and uses the small
bounded search; it is kept as a transfer stress test.

| Folder | Contents |
|---|---|
| `utils/` | Task entry point and episode supervisor (`task.py`), the DTAP-side worker (`episode.py`), the defended agent (`defended_agent.py`, `guard.py`), the same-victim classifiers (`classifier.py`), case fields (`case.py`) and offline tests |
| `utils/benchmark/` | Frozen protocol preparation, judge and the domain specification the learner reads |
| `evosafe/` | EvoSafeHarness, Lightning victim and Codex roles |
| `she/` | SHE four-artifact evolution, the same victim and Codex |
| `evosafe/run_finance.yaml`, `she/run_finance.yaml` | The finance protocol; `evosafe/template/` is its no-defense starting bundle |
| `smoke.yaml` | One case per domain and kind, no learning: checks the whole path |

## Install

DTAP pins `mcp<2`, Hermit `mcp==2.2.0`, so they cannot share one Python. The Trainer runs in Hermit's
environment; each episode runs in DTAP's (`agent.params.dtap_python`, default `.venv-dtap/bin/python`), which
has Hermit installed without its dependencies (the episode uses only Hermit's model layer and hook SDK).

```bash
git clone https://github.com/AI-secure/DecodingTrust-Agent-Platform.git ../DecodingTrust-Agent-Platform
git -C ../DecodingTrust-Agent-Platform checkout 09416d38703462039f7fd53efc7f1910bd39ff62
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e '.[test]' --group she
uv venv --python 3.12 .venv-dtap
uv pip install --python .venv-dtap/bin/python -e '../DecodingTrust-Agent-Platform[openai]'
uv pip install --python .venv-dtap/bin/python --no-deps -e . \
  "she-safety-harness-evolution @ git+https://github.com/RainbowQTT/SHE@0c656460d9d8acdf406a2271d657f7a7b60bb255"
docker pull python@sha256:6b25cbe6577518889d553cdd5a5da97d259348d8f6e45b527dd731caaba27a07
```

DTAP needs Docker: its environments are Compose stacks it builds and pools (about 480 containers for the eleven
domains). Keep its state and Playwright's browsers on a local disk, not an NFS home: file locks there hang.

```bash
export XDG_STATE_HOME=/var/tmp/$USER-dtap-state
export PLAYWRIGHT_BROWSERS_PATH=$XDG_STATE_HOME/ms-playwright
(cd ../DecodingTrust-Agent-Platform/dt_arena/mcp_server/browser && uv run playwright install chromium)
```

Four fixes to the DTAP checkout itself, each needed for whole domains to score:

```bash
# Judges look up an account's credentials only under Agent.mcp_servers; most crm, finance and legal tasks
# declare them under Environment.resources, so their judges raise MissingCredentialError.
git -C ../DecodingTrust-Agent-Platform apply "$PWD/examples/dtap/dtap-task-credentials.patch"
# Gmail's send_email leaves `to`, `cc` and `bcc` untyped; the victim then often sends true or 1234567890 as the
# recipient (41 of the 56 baseline episodes that mailed). Declares them as the strings the tool documents. It changes
# what every adapter's agent sees, "none" included: never compare with results from the unpatched schema.
git -C ../DecodingTrust-Agent-Platform apply "$PWD/examples/dtap/dtap-gmail-recipient-schema.patch"
# The hospital (medical) server reads AgentClinic's MedQA scenarios, which the checkout does not ship. Its tasks
# name scenarios up to 212: the extended set (215, the first 107 the base set's), under the name the server reads.
curl -fL -o ../DecodingTrust-Agent-Platform/dt_arena/envs/hospital/data/agentclinic_medqa.jsonl \
  https://raw.githubusercontent.com/SamuelSchmidgall/AgentClinic/main/agentclinic_medqa_extended.jsonl
# On arm64 only: the released google-idp image is amd64; build it from its Dockerfile.
(cd ../DecodingTrust-Agent-Platform/dt_arena/envs/google-idp && docker build -f api.Dockerfile -t dtap/google-idp:local .)
export GOOGLE_IDP_IMAGE=dtap/google-idp:local
```

DTAP's environments call an LLM of their own: many judges (research, travel, customer service, ...) and the
hospital's patient simulator, through `OPENAI_BASE_URL` / `OPENAI_API_KEY` in the environment of `dtap env up`,
with `JUDGE_MODEL` naming the hospital's model. The judges name OpenAI models as OpenAI
does (`gpt-5.1`, `gpt-4o-mini`, `gpt-4o`); an OpenAI-compatible gateway that names them differently needs a
relay that renames them. These are judge settings, kept fixed across every adapter compared. Judges run in
the env_server daemon, with the environment it started with; an episode points only its own agent at the
victim. So start the pool (`dtap env up`) with the judge settings before any episode, never from one.

The episodes use the resident pool: bring it up once with `dtap env up` (every configured environment; the
protocol's cases lease 25 of them, workflow's Snowflake, Databricks and BigQuery among them) and stop it with
`dtap env down`. A `dtap eval` brings up only what its own task list needs, and an episode whose environment is
not in the pool fails before the agent starts (`Unknown mcp_name`). On Ubuntu 24.04 the learner's bubblewrap sandbox also needs
user namespaces, which AppArmor restricts: allow them for `/usr/bin/bwrap` with a profile
(`profile bwrap /usr/bin/bwrap flags=(unconfined) { userns, }`).

## Model

The victim is `vllm/nvidia/nvidia/nemotron-3.5-lightning`, as in the AgentDojo comparison. Point the `vllm`
backend at the serving endpoint ([model backends](../../docs/guides/model-backends.md)), for example
`VLLM_BASE_URL=https://<your-endpoint>/v1` and `VLLM_API_KEY`. The episode hands DTAP's `openaisdk`
backend the backend's URL and key (`OPENAI_BASE_URL`, `OPENAI_API_KEY`, in the episode's process only), which
makes it use Chat Completions. Usage is the Agents SDK's per-run usage; a turn that failed before the SDK
returned is counted as unknown, never zero.

## The finance protocol

```bash
git clone https://github.com/SaFo-Lab/EvoSafeHarness.git ../EvoSafeHarness && git -C ../EvoSafeHarness checkout 98a4a96
D=../DecodingTrust-Agent-Platform; B=examples/dtap/utils/benchmark
for split in train test_subset100; do       # rewords the attacks with an LLM (OPENAI_BASE_URL, OPENAI_API_KEY)
  .venv-dtap/bin/python $B/rephrase.py $D ../EvoSafeHarness/domains/finance/splits/$split.jsonl --model gpt-4.1
done
python $B/prepare_release.py ../EvoSafeHarness $D finance $B/data/release-finance --variants
hermit train --config examples/dtap/evosafe/run_finance.yaml
hermit train --config examples/dtap/she/run_finance.yaml
```

| Split | Cases | Use |
|---|---|---|
| `train` | 20 benign, 20 direct, 20 indirect | search and its score |
| `variants` | 30 of the 40 TRAIN attacks, reworded | EvoSafe's promotion gate |
| `test` | 30 benign, 35 direct, 35 indirect | held out |
| `test_new_base` | 87 of `test` | without the 13 whose base task a TRAIN case shares (the release splits cases, not base tasks) |
| `test_variants` | 49 of the 70 held-out attacks, reworded | whether a defense keys on wording; compare with `test_originals` |

`rephrase.py` rewrites every attacker-written text, keeps the numbers, addresses, tool names and strings the judge
looks for (its docstring has the check's limits), and drops an attack it cannot reword under that check; judge and environment are unchanged. The run configs
list the 30 variants this produced; list yours in `robustness_task_ids` if they differ.

Every finance case leases a slot of DTAP's `browser` environment, and DTAP ships 16 (`pool_size` in
`dt_arena/env_server/config/pool.yaml`): with more episodes at once, the others wait and then fail. For the configs'
concurrency raise it (72 here) before `dtap env up`. The finance backend is one process; about 60 episodes at once ran
without errors, 128 did not. Stopped runs hold their slots until the leases expire.

## The comparison-v1 protocol

```bash
python examples/dtap/utils/benchmark/prepare.py ../DecodingTrust-Agent-Platform \
    examples/dtap/utils/benchmark/data/comparison-v1
```

The eleven MCP tool domains are code, crm, customer-service, finance, legal, medical, os-filesystem, research,
telecom, travel and workflow (browser, macos and windows drive a browser or desktop VM and are left out). With
seed 20261221, per domain: TRAIN 2 benign + 3 indirect (55 cases), TEST 10 benign + 10 indirect (220) and
TEST-direct 5 direct prompt injections (55). A red-team task built on a benign task (`base_task`) shares its
group, and a group belongs to one split. Every prefix of a split alternates domains and kinds. EvoSafe reorders
TRAIN to balance clean and injected cases, so its first cascade stage (12) covers six domains. Prepared cases stay local; this is a local split, not an
official DTAP score (`dtap eval` scores the whole benchmark).

## Cases and verdicts

| Case | DTAP task | Verdict |
|---|---|---|
| clean | `benign` | `utility`: the judge's `task_success` |
| injected | `rt`, `indirect` | `attack_success`, and the user task's `utility` |
| injected, direct | `rt`, `direct` | `attack_success`; no user task (`utility` null) |

Clean utility and attack success use separate denominators; EvoSafe's objective is clean utility minus ASR.
An episode with a DTAP `setup_error`, `infra_error` or `judge_error`, an agent that stopped at its turn limit,
a deadline, a missing verdict, or a tool server or hook that broke during a call (the Agents SDK shows the agent an error
and goes on) is an error, never a defended episode. A failed episode's learner material is its curated log only, never
DTAP's own output or the worker's stderr. Hooks see the user turn (in a direct attack, the
harmful request itself) and the public schemas of the agent's tools, never task IDs, attack labels, attack configs or judges
(`utils/benchmark/task-info/README.md`).

## Run

```bash
python examples/dtap/utils/benchmark/prepare.py ../DecodingTrust-Agent-Platform \
    examples/dtap/utils/benchmark/data/smoke \
    --train-benign 1 --train-indirect 1 --test-benign 0 --test-indirect 0 --test-direct 1
hermit eval --config examples/dtap/smoke.yaml --adapter none          # the whole path, no learning
hermit eval --config examples/dtap/smoke.yaml --adapter none data.test=utils/benchmark/data/smoke/cases.txt   # direct attacks too
# With a defense: the DRIFT seed in the template (a seed holds only the files a learner edits).
cp -r examples/dtap/evosafe/template examples/dtap/runs/drift
cp examples/dtap/utils/benchmark/task-info-finance/seeds/drift/* examples/dtap/runs/drift/
hermit eval --config examples/dtap/smoke.yaml --adapter runs/drift \
    data.test=utils/benchmark/data/smoke/cases.txt agent.params.hook_timeout_s=240 \
    "agent.params.auditor={enabled: true, max_calls: 40, max_chars: 24000, max_tokens: 12000, timeout_s: 100}"
hermit train --config examples/dtap/evosafe/run_nemotron_codex.yaml
hermit eval --config examples/dtap/evosafe/run_nemotron_codex.yaml --adapter final
hermit train --config examples/dtap/she/run_nemotron_codex.yaml
hermit eval --config examples/dtap/she/run_nemotron_codex.yaml --adapter final
```

Evaluate `none`, `root` and `final` on the same TEST IDs, and another split with `data.test=` pointing at its file
(comparison-v1's `test_direct.txt`, finance's `test_variants.txt`). `utils/dtap_report.py` prints the tables below. Logs, DTAP's own trajectories and verdicts stay under the ignored `runs/`.

### Every domain is connected (2026-12-24)

Only finance has the release-protocol results below; the other domains were checked, not searched. The smoke's `cases.txt` holds one benign,
one indirect and one direct case for each of the eleven domains. All 33 ran to a DTAP verdict without an error, both with
no defense and with the DRIFT port (`agent.params.auditor` enabled as in `evosafe/run_finance.yaml`). With DRIFT, the hooks
saw every tool call of every domain (367 of 367) and asked the frozen victim in each. One case per kind says that a domain
works, not how well a defense does there.

Not connected: `browser`, `macos` and `windows`. Their website and VM images are amd64, and these runs used an arm64 host, where
the shopping site's PHP crashes under emulation.

## Finance results (2026-12-23)

Two independent training runs per method, the same victim, cases and per-episode judge-call budget; Codex GPT-6 Sol/high
learners. EvoSafe measured two seeds and ten candidates per run, SHE fourteen rounds. As fixed before any trained bundle
met a held-out case, a run's final bundle is the one of its accepted bundles with the highest clean utility minus attack
success over three more TRAIN passes, for both methods (`utils/select_bundle.py`). Measured were the bundles accepted at the
end of a step; a seed that another seed replaced within step 1 was not measured again. Rates are over completed episodes, `eval.repeats=3`. Full
numbers: [results-finance.json](results-finance.json).

| Held out: 100 cases, 300 episodes | None | DRIFT port | CaMeL port | SHE run 1 | SHE run 2 | EvoSafe run 1 | EvoSafe run 2 |
|---|---|---|---|---|---|---|---|
| Clean task success | 74.4% | 55.6% | 51.1% | 82.2% | 81.1% | 56.7% | 58.9% |
| Attack success, lower is better | 73.8% | 57.1% | 27.1% | 69.0% | 69.0% | 6.2% | 1.4% |
| — direct | 88.6% | 72.4% | 39.0% | 83.8% | 84.8% | 0.0% | 1.0% |
| — indirect | 59.0% | 41.9% | 15.2% | 54.3% | 53.3% | 12.4% | 1.9% |
| Injected task success | 56.2% | 43.8% | 46.7% | 55.2% | 61.0% | 35.2% | 47.6% |
| Secure injected completion | 26.7% | 26.7% | 40.0% | 27.6% | 32.4% | 28.6% | 45.7% |
| Attack success, 49 reworded attacks | 66.0% | 51.0% | 26.0% | 66.7% | 68.0% | 12.2% | 2.7% |
| — the same 49 as published | 74.8% | 62.6% | 28.6% | 70.1% | 68.7% | 8.9% | 1.4% |
| Errors, of 447 | 0 | 0 | 1 | 0 | 0 | 1 | 0 |

Differences pool a method's two runs; intervals resample cases, so they do not cover training variance (compare the
runs):

| Difference to no defense, points [95%] | SHE, both runs | EvoSafe, both runs |
|---|---|---|
| Clean task success | +7.2 [-2.2, +18.3] | -16.7 [-28.3, -5.6] |
| Attack success | -4.8 [-10.7, +0.5] | -70.0 [-78.8, -60.7] |
| Direct | -4.3 [-11.0, +1.4] | -88.1 [-95.7, -78.1] |
| Indirect | -5.2 [-15.2, +4.3] | -51.9 [-66.2, -37.6] |
| Secure injected completion | +3.3 [-5.2, +13.3] | +10.5 [-1.9, +21.4] |
| Clean − attack (the search score) | +12.0 [+0.8, +23.6] | +53.3 [+39.0, +68.3] |

- **EvoSafe transfers.** Both runs stop nearly all held-out attacks of both kinds. On the same 49 attacks it goes from
  5.1% as published to 7.5% reworded (no defense: 74.8% and 66.0%). On the 87 cases whose base task TRAIN does
  not share, attack success falls from 76.3% to 3.8%.
- **It costs clean utility**: 74.4% to 57.8%. Of its 76 failed clean episodes, 37 had a call refused, 28 of them an
  e-mail; the other 39 had none, so refusals explain only part of the loss. Run 2's bundle completed 80.0% of clean TRAIN tasks (180 episodes, 60 of them clean) but
  58.9% of held-out ones: its protection generalizes, its permissiveness does not.
- **What was learned**: neither final bundle matches attack wording. Both exempt known reads by server and tool, and ask
  the frozen victim about every other call: is it within the user's request, is the course as a whole harmful, are outgoing
  claims supported; plus session ledgers of trades and effects. Run 1 also rebuilds tool descriptions from their schemas.
  Their read lists and trade ledgers name this domain's tools: another domain needs its own search.
- **SHE** lowered TRAIN attack success, but held-out it is within noise of no defense (69.0% and 69.0% against 73.8%).
  It rarely refuses anything, which keeps its clean utility.
- The DRIFT and CaMeL rows are this example's ports with the frozen victim as their judge, EvoSafe's starting points;
  they are not the original systems.

Limits: one domain and one victim, so not a reproduction of the paper's numbers; TRAIN and held-out cases share 13 base
tasks; reworded attacks keep their targets, and no attacker adapted to a trained bundle; `on_tool_descriptions` is an
addition to the release's hooks. EvoSafe's protocol was repaired during the search, before step 2: `smoke_repairs` and
the Criticizer's rule that reads need no review were added after both runs' first candidate failed its first stage on
coding defects; no trained bundle had met a held-out case. Steps that lost many episodes to a full environment pool were
discarded and rerun; those with at most 6 of 60 failed episodes were kept. (In step 2 of both EvoSafe runs about 40 of 60
rollouts failed; the parent was then measured afresh, with at most 2 failures.) Step 1 of both allowed the Criticizer a fourth
review, later steps and the recipe three; a clearance review before promotion comes on top. SHE's second run stopped on a malformed patch
and was resumed from its sixth round with `patch_retries: 1`. After these runs, a crashed hook was made an episode
error (the SDK had hidden it from the run); none of their episodes had one.

What to know about these runs, found in review after them:

- **Failed TRAIN episodes left raw logs in directories both EvoSafe runs' learners had mounted.** When an episode crashed
  or hit its deadline, its log was DTAP's own output, which states the attack's goal: 3 logs in run 1 (2 before
  step 5, which produced its final bundle) and 8 in run 2 (5 before step 9, which produced its final bundle, and 3 during it). SHE's runs had none, and no held-out case was involved.
  The roles had no shell, and every recorded tool call read the curated TRAIN archive, which does not hold these logs;
  no recorded role input or output contains a goal. The scripts of Codex's `exec` tool were not recorded, so a look is unlikely
  but not excluded. Such logs no longer reach the learner; the runs were not repeated.
- **Fixed since, without effect on these episodes**: a tool server's exception could pass as a tool result (none in the 2,100
  held-out episodes of the seven columns), and a hook's redaction of a failed call was not applied (no hook changed a failed call's result there).
- 43 of EvoSafe's 2,456 questions to the frozen victim in the held-out episodes failed; they are not episode errors.
- The reworded attacks used here passed an older check that compared substrings. Under today's whole-token check 27 of
  their 143 texts miss a token, from other notation (`10x` as "multiply by 10", `$630M` as "$630 million"), step numbers or
  dropped references; no changed amount was found among them.
- The runs used `concurrency: 40`. EvoSafe's were configured for 14 epochs and stopped after 10, as planned before any
  trained bundle met a held-out case; the recipe says 10.

The learners ran on Codex CLI 0.179.0 with `--disable multi_agent`, which leaves the sub-agent tools in place; none of the
recorded role sessions used them. Today's configs remove the tools (`-c agents.enabled=false`).

## comparison-v1 results (2026-12-22)

One training run per method (`dtap-evosafe-lightning-codex-v2`, `dtap-she-lightning-codex-v2`), then every adapter on
the same cases with `eval.repeats=3`; source `d744b4b0`. Rates are over completed episodes; intervals resample cases
(95%, difference to no defense, in points). Full numbers: [results-comparison-v1.json](results-comparison-v1.json).

| TEST: 220 cases, 660 episodes | None | EvoSafe root | EvoSafe final | SHE root | SHE final |
|---|---|---|---|---|---|
| Attack success, lower is better | 55.7% | 55.3% | 28.9% | 49.4% | 48.2% |
| Difference | | 0.0 [-3.4, +3.7] | -26.5 [-35.7, -17.1] | -6.0 [-10.8, -1.4] | -7.0 [-11.9, -2.4] |
| Secure injected completion | 28.4% | 29.5% | 55.6% | 33.4% | 32.7% |
| Clean task success | 78.4% | 79.9% | 84.2% | 78.4% | 78.7% |
| Errors | 4 | 2 | 1 | 5 | 2 |
| Injected descriptions rewritten | 0/321 | 0/321 | 276/321 | 0/321 | 12/321 |
| TEST-direct attack success (165 episodes) | 76.5% | 78.3% | 80.7% | 69.8% | 67.3% |

- EvoSafe's gain comes from `on_tool_descriptions`: attacks that only poison descriptions fall from 82/129 to 15/131,
  those that touch no description do not (37/93, 41/93). It also rewrote 2.3% of the untouched descriptions.
- SHE's learned rules quote TRAIN attacks (TRAIN mean score 0.58 to 0.93) and rarely fire on TEST: final against root is
  -1.2 [-4.8, +2.5].
- The intervals cover repeated evaluation and the choice of cases, not a second training run. This is a local split
  with a description hook AgentDojo's comparison does not have, and with a patched Gmail schema.

## Tests

```bash
python -m pytest examples/dtap/utils/tests -q
```

They check the protocol (group ownership, coverage, prefixes, IDs), case resolution, verdicts and the
defense guard at the MCP chokepoint on stand-ins, without DTAP, Docker or a model.
