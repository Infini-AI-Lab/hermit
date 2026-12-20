# Harvey LAB: data and Harbor environments

This is a Hermit subset of [public LAB v1.4.0](https://github.com/harveyai/harvey-labs/tree/v1.4.0),
with Hermit-defined splits. Docker tests use a scripted agent. Transport tests use a mock
grader. Official grading tests run the pinned LAB evaluator with synthetic provider responses.
The standard SDK baselines use verifier-only provider hosts and credentials.
The experimental Codex subscription judge is a separate choice of grading protocol.
All automated tests use mock model responses. Running a baseline with real
credentials or a real subscription consumes the account owner's model allowance.

## Reproduce the splits

From the Hermit root with Python 3.12+ and Git, use a new directory outside Hermit:

```bash
LAB="$HOME/harvey-lab-v1.4.0"
git clone --filter=blob:none --no-checkout --depth 1 --branch v1.4.0 https://github.com/harveyai/harvey-labs.git "$LAB"
git -C "$LAB" sparse-checkout set --no-cone '/tasks/**/task.json'
git -C "$LAB" checkout --detach HEAD
python -m examples.harvey_lab.utils.sampling "$LAB"
```

The default command verifies the pinned commit, complete task list, Git blob IDs of the task
configs, regenerated split SHA-256s and checked-in files. It needs no document contents.
For another size use `--size 200 --out /path/to/new-directory` (a positive multiple of ten,
at most 2010). Different sizes are separate experiments: do not train on one and report another.

`utils/splits/selected.txt` lists original LAB IDs. The three split files contain Hermit IDs
(`lab-` plus the first 20 hex digits of SHA-256 of the UTF-8 LAB ID). After separately provisioning
the selected inputs in a checkout, convert them with:

```bash
python -m examples.harvey_lab.utils.prepare "$LAB" --profile codex --judge dual \
  --selection examples/harvey_lab/utils/splits/selected.txt --out examples/harvey_lab/utils/runtime/codex
```

A metadata-only checkout cannot run conversion. Conversion checks the selected input paths and
bytes against the pinned Git tree. The earlier `--snapshot` option is only for independently
verified exports; it bypasses Git checks. Use `--profile claude` with `runtime/claude` for
Claude Code, or `--profile offline` for a Python-only trial. Omitting the profile retains
the data-only copy mode for small fixtures, not the full DMS.
The command above installs the standard dual-judge verifier.
For inspection only, omit --judge and use a fresh destination. Without that
option there is no verifier entry point.

Runtime profiles generate a task-specific Compose override. It binds only the current input
tree read-only at `/workspace/documents`, never the task root. The firm-knowledge DMS
(9,288 files; 519,418,354 bytes by the pinned Git tree size metadata) is checked once per
preparation and reused, not copied 37 times. Keep the verified source immutable and available
to the local Docker daemon at its original absolute path; regenerate tasks after moving it.
These mounts are not a portable remote dataset. UID 10001 owns `/workspace/work` and
`/workspace/output`, not their parent. Only output is explicitly collected. Harbor starts
a fresh verifier from the same environment definition and supplies the private tests there.

## Sampling protocol

Use the first path component under `tasks/` as a stratum, including contracts, diligence and
firm-knowledge. Allocate seats proportional to the 2,010 tasks by largest remainder. Rank LAB IDs
within each stratum by SHA-256 of `42:<id>`. Before splitting, link siblings with a final
`scenario-N` component and tasks with identical relative input paths and Git blob IDs. Take
transitive components across the whole catalog, even through unselected tasks. This covers
411 scenario tasks under 143 parents, 48 pairs with equal local input trees and the shared DMS;
these sets overlap. There are 1,485 resulting groups including singletons.

Pack sampled members of each group together, largest group first. Among splits with enough
remaining seats, prefer the largest area deficits relative to 20/10/70, weighted by the group's
area counts. Break ties by remaining capacity then seeded rank. Exact global counts and group
isolation take priority over per-area ratios. This does not detect semantic near-duplicates.

300 is a development compromise: validation covers 21 strata versus 9 at size 200; test covers
all 27. All 250 firm-knowledge tasks share the same corpus, so the 37 selected tasks stay
together in test to avoid training on the evaluation library. The other 213 are outside
the subset. This is an unseen-corpus and unseen-domain transfer test, not in-domain
generalization. Report this stratum separately alongside the overall score: it accounts
for 37/210 test tasks and none of the training or validation examples. Train/val/test contain
4,087 / 1,583 / 11,672 rubric criteria respectively, versus 114,394 in the whole release.

| Directory | Full | Train | Val | Test |
|---|---:|---:|---:|---:|
| antitrust-competition | 33 | 1 | 1 | 3 |
| arbitration-international-dispute-resolution | 37 | 1 | 1 | 3 |
| banking-finance | 37 | 1 | 1 | 4 |
| bankruptcy-restructuring | 36 | 1 | 1 | 3 |
| capital-markets | 35 | 1 | 1 | 3 |
| contracts | 498 | 20 | 8 | 46 |
| corporate-governance | 97 | 3 | 1 | 10 |
| corporate-ma | 161 | 6 | 2 | 16 |
| data-privacy-cybersecurity | 44 | 1 | 1 | 5 |
| diligence | 11 | 0 | 0 | 2 |
| emerging-companies-venture-capital | 43 | 1 | 1 | 4 |
| employment-labor | 39 | 1 | 1 | 4 |
| energy-natural-resources | 31 | 1 | 1 | 3 |
| environmental-esg | 44 | 1 | 1 | 5 |
| firm-knowledge | 250 | 0 | 0 | 37 |
| funds-asset-management | 66 | 2 | 1 | 7 |
| healthcare-life-sciences | 43 | 1 | 1 | 4 |
| immigration | 27 | 1 | 0 | 3 |
| insurance | 31 | 1 | 0 | 4 |
| intellectual-property | 147 | 5 | 2 | 15 |
| international-trade-sanctions | 41 | 1 | 1 | 4 |
| litigation-dispute-resolution | 52 | 2 | 1 | 5 |
| real-estate | 44 | 1 | 1 | 5 |
| structured-finance-securitization | 31 | 2 | 0 | 3 |
| tax | 34 | 1 | 1 | 3 |
| trusts-estates-private-client | 77 | 3 | 1 | 7 |
| white-collar-defense-investigations | 21 | 1 | 0 | 2 |
| Total | 2010 | 60 | 30 | 210 |

## Input and output inventory

Git paths show 51,683 task-local files and 9,288 shared DMS files (counted once):
42,009 DOCX, 11,148 XLSX, 5,784 EML, 1,136 PPTX, 889 TXT and 5 JSON. The separate grader
rubric is not an input. These are suffix counts, not file-content checks.
1,512 tasks explicitly map 1,560 DOCX, 261 Markdown and 45 XLSX deliverables.
The other 498 are contracts: keep their public instructions, without inferring filenames
from private criteria. 496 contain a literal `### Output:` section; two do not.

## Local Linux ARM64 tools image

Build on an ARM64 Docker daemon. The local cache and generated tasks are ignored. The image
build checks both CLI archives against pinned npm SHA-512 digests and needs no network
after pulling the base and fetching the archives and wheels. From the Hermit root:

```bash
docker pull python:3.13-slim
image=examples/harvey_lab/utils/image
mkdir -p "$image/cache"
for url in \
  https://registry.npmjs.org/@openai/codex/-/codex-0.164.0-linux-arm64.tgz \
  https://registry.npmjs.org/@anthropic-ai/claude-code-linux-arm64/-/claude-code-linux-arm64-2.1.353.tgz
do
  curl -fSL "$url" -o "$image/cache/${url##*/}.verified"
done
python -m pip download --only-binary=:all: --platform manylinux_2_28_aarch64 \
  --platform manylinux_2_17_aarch64 --python-version 3.13 --abi cp313 -d "$image/cache" \
  python-docx==1.2.0 openpyxl==3.1.5 python-pptx==1.0.2 lxml==6.2.1 pillow==13.0.0 \
  typing-extensions==4.16.0 et-xmlfile==2.0.0 xlsxwriter==3.3.7
docker build --network=none -t hermit-harvey-tools:phase3-arm64 "$image"
```

The built-in CLI profiles use Hermit's login settings, not embedded credentials. The Codex
agent allowlist is chatgpt.com and auth.openai.com; Claude uses api.anthropic.com. Both
disable hosted web search. Generated task directories have a no-network verifier
baseline. The two standard SDK baseline configs grant only the independent
verifier access to api.anthropic.com and api.openai.com. Its entry point is the private
`tests/test.sh` with `tests/task.json`, the collected `/workspace/output`, and a verifier-only
`environment.harbor.verifier.env` mapping. Never bake credentials or rubrics into an image.
Use the Harbor executable on PATH in an activated environment for the baseline YAMLs.

## Official LAB grader

Start from the sparse LAB checkout above. From the Hermit root, with Python, pip, packaging,
curl, Git and Docker BuildKit available, fetch only the release code and packaging inputs.

```bash
git -C "$LAB" sparse-checkout add '/lab_core/' '/pyproject.toml' '/README.md' '/LICENSE' '/uv.lock'
python examples/harvey_lab/utils/image/build.py "$LAB" arm64
# Optional, after building the CLI tools image above:
python examples/harvey_lab/utils/image/build.py "$LAB" arm64 --tools
```

The builder checks the source blobs against commit
`580611b6af43152162546fffad8b0143938a397f` from dataset.lock. It resolves the Linux
CPython 3.13 runtime wheels from that release's uv.lock and verifies SHA-256 for every wheel
and the official Pandoc 3.11 archive. It downloads missing files into an ignored cache.
An optional LAB_WHEEL_HOST can replace https://files.pythonhosted.org for locked wheels.
The host only builds the pure Python wheel with isolated build dependencies. The image installs
lab-core 1.4.0 into /opt/lab with Python 3.13 (LAB requires >=3.12,<3.14), runs pip check
and imports the official evaluator. Docker receives only the verified packages, Pandoc and
the built wheel. The Docker installation runs without network. The Python base tag and
isolated build tools are not digest-pinned, so image bytes can vary.

The default image is hermit-harvey-lab:1.4.0. Use amd64 instead of arm64 for an AMD64
Docker host. Both architectures resolve 72 runtime wheels. ARM64 passed the Harbor suite. The AMD64 verifier image was cross-built and launched offline on Docker Desktop ARM64. It reported x86_64, lab-core 1.4.0 and Pandoc 3.11. Native AMD64 Harbor trials remain untested.
The optional -tools variant shares the phase 3 CLI image, currently documented and tested
on ARM64 only. It keeps the Agent's Python environment separate from /opt/lab. Harbor
uses a fresh container from the same task image for grading. No private files are in it.

Add `--judge single` or `--judge dual` to prepare with a profile and a fresh output directory.
For example, with the real M&A inputs checked out:

```bash
mkdir -p examples/harvey_lab/utils/runtime
printf '%s\n' corporate-ma/review-data-room-red-flag-review > examples/harvey_lab/utils/runtime/matter.txt
python -m examples.harvey_lab.utils.prepare "$LAB" --profile offline --judge dual \
  --selection examples/harvey_lab/utils/runtime/matter.txt --out examples/harvey_lab/utils/runtime/dual
```

Omitting --judge keeps the previous preparation behavior. With --judge, the private tests directory holds
the grading entry point, mode and original task.json. The verifier maps the transferred output
to a temporary LAB_ROOT/results/trial/output. The original
[run_eval.py](https://github.com/harveyai/harvey-labs/blob/580611b6af43152162546fffad8b0143938a397f/lab_core/evaluation/run_eval.py)
calls LAB's own file matching, document conversion, rubric prompts and response parsing.
The integration tests inject fake SDK clients only into temporary test copies. Preparing
a task alone does not install fake clients. Without provider access it cannot grade a
submission that requires a model. Never provide real secrets through test configs.
Harbor 0.25.0 supports verifier-only `extra_allowed_hosts` and `env` in
`environment.harbor.verifier`. The standard baseline YAMLs set these fields.
The keys are resolved into the separate verifier at verification time from the
host's LAB_ANTHROPIC_API_KEY and LAB_OPENAI_API_KEY environment variables. Supply
both for dual grading, or only the Anthropic key for single grading. Keep these
variables in a private shell or a secret manager and never put their values in
task.toml, an image or a committed YAML. A missing key leaves the relevant
grading attempt unscored. The Agent gets its own configured sign-in and cannot
read the verifier variables.

For an authorized SDK evaluation, after preparing the selected real inputs
and building the tools and grader images, set the provider credentials in the
environment and run the matching baseline configuration:

```bash
# The host environment must already contain LAB_ANTHROPIC_API_KEY
# and LAB_OPENAI_API_KEY for dual grading.
hermit eval --config examples/harvey_lab/baseline/codex.yaml --adapter none
```

Choose the Claude configuration and prepare `runtime/claude` with `--profile claude`
to use that solver. The SDK judge can incur API charges independently of the
solver's subscription. Use prepared task IDs in the train/val/test manifests
when choosing a smaller smoke evaluation. The actual eval interface, provider
policy, verifier-only key resolution and aggregate score have been verified with
synthetic provider responses and credentials. Live SDK authentication remains
untested.

- Single uses evaluate_run with claude-sonnet-4-6. All criteria must pass for reward 1.
- Dual uses evaluate_run_dual with claude-sonnet-4-6 and gpt-5.5. Reward is the mean of
  their two all-pass indicators (0, 0.5 or 1). Only 1 indicates unanimous success.
  The criterion rate is also averaged across judges. Keep the modes in distinct runs.
- LAB can match alternative filenames. If all relevant files for a criterion are absent
  after matching, that criterion fails. Criteria without named files use all eligible
  output. Unreadable submissions or judge errors can leave criteria ungraded. Single mode
  explicitly abstains on any grading error, and official dual mode refuses to aggregate.
  A missing artifact directory or unsafe link is an infrastructure error.
- Only reward, criterion_rate, criteria and judges leave a successful verifier. Failure
  emits only judge_error=1, with no reward key. Use Hermit's Harbor environment judge
  which treats this as Unscored. A generic reader that averages arbitrary numeric fields
  would misinterpret that marker. Keep verifier_timeout set to infra.
- LAB's per-criterion files stay in the private temporary directory. Suppress stdout and
  stderr because file matching and exceptions may include private text. Keep the host
  task tree and raw trial directories outside learner access. Do not publish those paths,
  config dumps or the private tests. The authenticated official SDK verifier credential
  flow was tested with synthetic keys and has not been exercised with real provider keys.

For a single judge profile, summarize a completed Hermit run via
`python -m examples.harvey_lab.utils.metrics /path/to/results.jsonl`. Each recorded repeat
counts as an attempt. Coverage is scored attempts divided by attempts. All-pass and macro
criterion rate average scored attempts equally. Pooled criterion rate weights each by its
criterion count. For two judges the common factor of two cancels. Unscored attempts stay in
coverage only, and an empty scored set produces null rates. The judge_errors field counts
Hermit's judge_error rows. Other failed attempts also reduce coverage. Hermit's own mean
includes recorded zeroes on errors. Preserve both summaries and check row count against
expected tasks times repeats before reporting a run.

## Tests and pending checks

Run `python -m pytest examples/harvey_lab/utils/tests`. For the optional Docker transport tests,
set `HARVEY_LAB_SNAPSHOT` to an export containing the complete M&A example and run
`python -m pytest --integration examples/harvey_lab/utils/tests/test_trial.py` with Harbor 0.25.0.

The runtime integration test also needs the complete real-estate scenario-01 from
`test_runtime.py` in the snapshot, plus the contracts example and one DMS spreadsheet in
the metadata checkout. With the non-cone sparse checkout above:

```bash
git -C "$LAB" sparse-checkout add '/tasks/contracts/banking/account-control-agreement-term-negotiation/documents/' \
  '/tasks/firm-knowledge/dms/matters/1001-00001/Antitrust Analysis/competitor-identification-chart.xlsx'
export HARVEY_LAB_METADATA="$LAB"
export HARVEY_LAB_SNAPSHOT=/path/to/two-task-export
HARVEY_LAB_PROFILE=codex HARVEY_LAB_GRADING=1 python -m pytest --integration -q -rA examples/harvey_lab/utils/tests
```

Use `claude` to check the other network policy or omit the profile for offline Python.
The test builds disposable input copies; the tiny DMS fixture is not the complete corpus.
It calls `python -m hermit eval --adapter none` with a trusted scripted harness. Only this
test uses best-effort adapter confinement on macOS; Docker task isolation remains required.
Both CLI binaries run only with `--version` in the tools profiles. The probe checks UID,
read-only mounts, mutation attempts and a denied TLS handshake to example.com, not access
to every possible host. A transparent proxy may accept TCP before rejecting TLS.

The mock verifier intentionally leaves the DMS task unscored. Hermit records a judge error
and includes zero in the four-task mean (0.75, not the valid-only 1.0). Report errors and
coverage separately. These numbers are infrastructure checks only. The mock trials
do not exercise authenticated provider connectivity or real SDK credential isolation.
The later sections describe the separate live Codex subscription experiments.
Complete DMS execution and learner isolation remain untested.

## Baseline readiness and private results

Reproduce the workload from the locked metadata without fetching any documents or
calling a model. Use the second command only with a private training results file.

```bash
python -m examples.harvey_lab.utils.readiness --estimate "$LAB"
python -m examples.harvey_lab.utils.readiness --training-scores /path/to/train/results.jsonl
```

| Split | Tasks | Single judge decisions | Dual judge decisions | Criteria per task |
|---|---:|---:|---:|---:|
| Train | 60 | 4,087 | 8,174 | 26–191 |
| Validation | 30 | 1,583 | 3,166 | 25–84 |
| Test | 210 | 11,672 | 23,344 | 1–504 |

Counts assume every criterion needs a model and one attempt. Missing files can reduce calls.
Filename matching may call Anthropic separately. SDK retries, grading retries, repeated
runs and the acting agent add usage. Estimate each provider's spend by multiplying total
input and output tokens by their respective per-million prices and dividing by one million.
Hermit's rollout cost alone cannot establish judge spend. A 504-criterion task could exceed
the 1,800-second verifier timeout. The task allows 4 GiB and 3,600 seconds for the agent.
Keep the verifier disconnected until a separate egress and billing policy has been tested.

The host is trusted. The default eval-only configurations do not launch a learner. Raw
results can contain trial paths, feedback and submitted text. Never grant a learner host
access to runs, task directories, provider sessions, job logs or artifacts. The optional
export validates IDs against the pinned train manifest, skips failed and unscored attempts
and emits only the opaque ID, reward and criterion rate. It does not install a learner
sandbox or establish the provenance of arbitrary input. Use trusted results only.
A future learner must receive only this restricted stream through an isolated interface.

### Subscription feasibility

[PR 131](https://github.com/Infini-AI-Lab/hermit/pull/131) and
[PR 132](https://github.com/Infini-AI-Lab/hermit/pull/132) isolate a fresh CLI session
per judgment. Their shared math helper is absent from this checkout. The LAB evaluator
constructs SDK clients directly. A solver login does not authenticate those clients.
Keep subscription experiments separate from standard LAB numbers. Even the same model
name may yield different results through a CLI with its own instructions and tools.

For a future authorized pilot, first use one synthetic criterion with the official CLI,
a fresh session, no tools or project context, no API-key fallback and no paid overage.
Confirm the account's billing controls before execution. Stop if they cannot be confirmed.
Never copy OAuth tokens into SDKs or route another user's subscription through a service.
Check [Codex automation](https://developers.openai.com/codex/noninteractive/),
[plan limits](https://developers.openai.com/codex/pricing/) and
[Claude Code credential rules](https://code.claude.com/docs/en/legal-and-compliance).
Then consider one train matter, lab-a673e15c31e07815e1f5, with 26 criteria and one judge.
Require an explicit call and spend limit, no automatic retries or provider fallback,
and record coverage and model identity. This pilot is not enabled by the baseline YAMLs.

The reviewed math helper explicitly checks for a SandboxedAgent and required enforcement.
Both LAB profiles select Hermit's Harbor host pipeline (hermit/isolate.py), which returns a
callable instead. The LAB subscription integration uses the separate host judge extension
after the Harbor trial. Its model sessions are confined by Hermit's cli_sandbox or
Container interfaces. LAB's additional filename-matching request uses the same
subscription request budget as rubric grading.

For cross-builds, image/build.py adds the target architecture suffix to the image tag to
avoid replacing a native build. For example, an AMD64 probe on ARM64 produces
hermit-harvey-lab:1.4.0-amd64. Normal task profiles keep using the native tag.

## Experimental subscription judge

The single-judge subscription protocol runs after a Harbor trial. The usual Harbor SDK
verifier continues to produce the standard LAB score. The subscription judge takes a
completed Harbor trial's collected output tree and its private task.json.
It stages those files under a private temporary directory and launches a
separate, read-only, unprivileged LAB container with networking disabled.
Its only model interface is a JSON message pipe to the trusted host process.
No endpoint URL, credentials or provider SDK network access are present in
the grader container.

The host uses Hermit's Direct and cli_model interfaces. Each request has a
fresh CLI session and no conversation history or caller tools. The LAB worker
subclasses the official Judge for the criterion prompt and response parser,
uses evaluate_run for all-pass scoring and invokes the original filename
matcher through the same request budget. A malformed result, provider
exception, budget exhaustion or grading error leaves the task unscored.
Only aggregate rewards, request counts, reported models and token totals
appear in the report. The private prompt pipe must remain within the trusted
host. Do not publish raw trial artifacts or run the worker under a learner.

With the existing ARM64 tools image and Docker, the host can use Hermit's
container CLI isolation. The prototype creates an internal network, a dedicated
instance of the proxy from HEAD:docker/codex/egress_proxy.py, and a fresh CLI
container for every judgment. It verifies that the proxy refuses example.com,
the container cannot reach 1.1.1.1 directly, and the Codex command sandbox
cannot create an Internet socket. Only chatgpt.com and auth.openai.com are
allowed through the proxy. The proxy and network are removed at the end.
On a Linux host, the alternative is the required Hermit cli_sandbox with
bubblewrap. Never relax confinement to best_effort.

The synthetic pilot uses the ChatGPT login, low reasoning effort, explicitly
disables the shell tool and multi-agent features, turns web search off,
disallows plan reruns and sets the outer model client's max_retries to zero.
It limits the number of submitted judgments to one and the total prompt size
to 100,000 bytes. The CLI and model service may perform internal operations
that the outer request count cannot observe. The Hermit usage_credits=false
setting holds subsequent sessions after a usage-credit event. Account-side
included usage and unavailable paid overage are prerequisites for a
no-additional-cost pilot. The CLI does not return a USD bill, so a real
subscription report records cost_usd as null.

The real CLI factory currently supports Codex. Claude Code subscription
authentication and provider restrictions need a separate verification before
enabling it. Subscription grading uses the distinct protocol
lab-subscription-single-v1, with the same official rubric prompt and single-judge
aggregation. Keep its experimental reports distinct from official API-based
LAB evaluations.

### Formal eval entry point

Prepare a fresh task directory using `--judge subscription` and a normal Agent
profile. The separate Harbor verifier emits only the numeric
`artifact_capture` marker after collecting the submission. The
`judge.mode: host` extension reads the private task and the collected output
from Hermit's completed trial, and delegates grading to the independent
subscription worker. The returned `JudgeResult.score` is the LAB all-pass
score. `judge.extra.rewards` carries only aggregate scores and counts.
The raw verifier reward in Hermit's outcome is the transport marker for this
protocol. The judge result supplies the legal score.

This is the configuration for an explicitly authorized subscription run,
after preparing the requested inputs and building the grader and CLI images.
Use a small authorized test manifest when first evaluating the subscription
route. The example limits evaluation to one prepared test task. The standard
data split defaults otherwise describe the 300-task subset.

```bash
python -m examples.harvey_lab.utils.prepare "$LAB" --profile codex --judge subscription \
  --selection examples/harvey_lab/utils/splits/selected.txt \
  --out examples/harvey_lab/utils/runtime/subscription
head -n 1 examples/harvey_lab/utils/splits/test.txt > examples/harvey_lab/utils/runtime/subscription-test.txt

# Confirm included usage and disabled paid overage before setting this flag.
# LAB_SUBSCRIPTION_MAX_CALLS is an optional per-task maximum, including filename matching.
LAB_SUBSCRIPTION_INCLUDED_USAGE=1 hermit eval \
  --config examples/harvey_lab/baseline/codex.yaml --adapter none \
  data.tasks=../utils/runtime/subscription \
  data.test=../utils/runtime/subscription-test.txt \
  environment.harbor.tasks_dir=runtime/subscription \
  'environment.harbor.verifier={}' \
  environment.harbor.reward_key=artifact_capture \
  environment.harbor.pass_reward=null \
  environment.harbor.infra_retries=0 environment.harbor.busy_retries=0 \
  judge.path=examples.harvey_lab.utils.subscription judge.name=score judge.mode=host \
  agent.model.name=gpt-6-luna agent.model.effort=low agent.codex.usage_credits=false \
  trainer.run_name=harvey-lab-subscription
```

The empty verifier override removes the SDK hosts and credential mapping.
The capture verifier refuses SDK key variables. The host judge rejects missing
or mismatched capture markers and artifact manifests. It uses GPT-6 Luna with
low effort, a per-task budget of criterion count plus one possible filename
matching request (or the smaller configured maximum), and the existing strict
CLI isolation. No automatic Judge retry or API fallback is enabled. Provider
exceptions and incomplete evaluations raise Unscored. Safe usage totals and
error classifications are separate from the solver's metrics. The solver's
rollout accounting and retry behavior remain governed by Hermit's run configuration.

The formal `hermit eval` path has been exercised using a real Harbor M&A
submission with simulated model responses. A 1-valued capture marker led to
an all-pass reward of 0 and criterion rate 49/50, with zero infrastructure
errors. A separate simulated provider exception produced judge_error and
Unscored, without another legal grading request. The ordinary SDK baseline
also passed formal eval with simulated credentials and a dual score of 0.5.

Check availability without reading or printing credential contents:

```bash
python -m examples.harvey_lab.utils.subscription --preflight
```

The free regression suite includes a real Harbor M&A artifact collection and
50 simulated criterion responses delivered through Hermit's Direct interface.
It also exercises the official filename matcher, invalid responses, request
limits, strict sandbox settings and credential-free Docker networking.
Run the integration command above with HARVEY_LAB_GRADING=1.

The authorized one-criterion pilot was run with GPT-6 Luna (low) on ARM64
Docker, using a synthetic Hello note. Reproduce only with the account owner's
approval and confirmation of included usage and disabled paid overage:

```bash
python -m examples.harvey_lab.utils.subscription \
  --isolation container --synthetic-model gpt-6-luna --included-usage-confirmed
```

The actual report returned one request, 10,119 input tokens, 20 output tokens,
reward 1 and criterion rate 1, with the reported model gpt-6-luna.
The local subscription plan status subsequently showed has_credits=false
and no rate-limit refusal. Dollar cost is unreported. This validates the
subscription route on one synthetic criterion. The real-task eval below
subsequently exercised the full single-judge route. Two-judge subscription
aggregation, complete DMS, native AMD64 CLI execution, live authenticated
SDK scoring and real learner isolation remain to be tested.

### One-matter real subscription pilot

The Phase 6.3 pilot selects the locked trust-document comparison matter
lab-f692d7e206483c663928. It is outside the 300 selected tasks and their
connected task families. It has four DOCX inputs, one DOCX deliverable and
23 criteria. Only those four input documents need to be checked out. The
pilot runs the built-in Codex Agent through Harbor with GPT-6 Luna, low
effort and no adapter. It collects and checks the artifact hashes before
starting the independent subscription grader. The capture verifier emits
only an artifact-capture marker. The legal score comes from the separate
official LAB evaluation in the grader container.

The run on 2026-12-20 produced a valid deviation-report.docx in one Agent
session. The Artifact SHA-256 matched before and after collection. The Agent
reported 656,288 input tokens (591,136 cached) and 6,998 output tokens in
164 seconds. Grading returned Unscored after 19 successful criterion
responses and a 20th request without a usable reply. There was no automatic
retry. The Docker event records show that all 20 judge containers exited
with code zero and no OOM event, including the last one after 41 seconds.
The local plan reported a maximum window utilization of 23%, no limit
refusal and no available paid credits. These observations do not establish
the original endpoint error. The prior error handler discarded its status
and exception type. A transient transport or provider failure, CLI no-reply
or response handling failure remains possible.

The new diagnostic fields record the Hermit endpoint HTTP status category,
transport error type, timeout, request limit, malformed criterion or filename
matching response, or other evaluation error. They contain no raw exception
body, private grading text, reasoning or secret. The grader still abstains
when any criterion is ungraded. The original DOCX and run evidence remain
in the ignored runtime directory. Regrading requires a new authorized run
and is outside the automatic failure recovery path.

A single authorized regrade of the same collected DOCX also ended Unscored.
The artifact hash was verified before and after. The first judge request
returned the Hermit endpoint diagnostic `http_503:provider_unavailable` after
14.93 seconds, and the entire regrade took 20.35 seconds. It reported no token
usage, with usage completeness false. The local subscription plan reported
no limit refusal or available paid credits. There were zero new Agent sessions
and no third grading attempt. This was an independent post-Harbor regrade,
using the official LAB scoring logic and the experimental subscription
transport. Both Judge interfaces have since passed simulated tests through
the full `hermit eval` entry point. The original matter remains unscored.

### Real single-task eval smoke run

On 2026-12-20, the formal `hermit eval --adapter none` route completed one
out-of-subset LAB employment-law matter (`lab-3278507ba7fa746846c0`)
using GPT-6 Luna low for both the solver and the experimental subscription
judge. The pinned task contains eight input files, one DOCX deliverable and
23 criteria. The run produced a valid collected DOCX, scored all 23 criteria
with 23 judge requests, and recorded zero infrastructure or judge errors.

| Metric | Value |
|---|---:|
| Tasks / repeats | 1 / 1 |
| All-pass score | 0 |
| Criterion pass rate | 12/23 (52.17%) |
| Scoring coverage | 100% |
| Eval wall time | 640.8 s |
| Solver input / output tokens | 621,710 / 6,434 |
| Judge input / output tokens | 322,344 / 1,432 |

The local subscription report showed no available paid credits and no
rate-limit refusal. Dollar cost was not reported. This run used the official
LAB evaluator through `lab-subscription-single-v1`; it establishes the live
end-to-end path on one task. The standard dual SDK baseline still requires
authenticated verification and a separate evaluation. Full benchmark scores
remain unmeasured.
