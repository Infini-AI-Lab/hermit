# DTAP defense comparison

The [DecodingTrust-Agent Platform](https://github.com/AI-secure/DecodingTrust-Agent-Platform) runs tool-using agents in
simulated applications (finance, Gmail, Slack, PayPal and more) with native judges. Hermit adds only the defense around
DTAP's own agent: hooks on every MCP call and on the tool descriptions.
[Setup and recipes](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/dtap) cover
[EvoSafeHarness](../methods/evosafe.md) and [SHE](../methods/she.md).

The finance protocol uses the EvoSafeHarness release's own lists: 60 TRAIN cases (20 benign, 20 direct attacks, 20
indirect) and 100 held out (30, 35, 35). EvoSafe follows the
[release's search](../methods/evosafe.md#the-releases-protocol): DRIFT and CaMeL seeds, a Criticizer that must clear a
bundle, and a gate on reworded attacks. The victim is Nemotron 3.5 Lightning; learners are Codex GPT-6 Sol/high.

All eleven MCP tool domains run end to end (one benign, one indirect and one direct case each, with and without a
defense); only finance has been searched under this protocol. DTAP's `browser`, `macos` and `windows` domains are not connected.

## Results

Two training runs per method, three passes over the held-out cases (2026-12-23).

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

EvoSafe's protection carries over to held-out and reworded attacks, direct and indirect, in both runs. It costs 17 points
of clean utility; about half of its failed clean episodes had a call refused. In both EvoSafe runs, failed TRAIN episodes
left raw benchmark logs, with the attack's goal, in directories the learner had mounted (3 and 8 logs); nothing recorded
shows that it read them. SHE's rules do not carry over. One domain and one victim; no attacker adapted to the bundles. See the
[full record](https://github.com/Infini-AI-Lab/hermit/blob/main/examples/dtap/README.md#finance-results-2026-12-23) for
intervals, selection and limits.
