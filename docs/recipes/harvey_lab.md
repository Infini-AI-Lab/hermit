# Harvey Legal Agent Benchmark

Run [Harvey LAB v1.4.0](https://github.com/harveyai/harvey-labs/tree/v1.4.0) with
Hermit's Codex or Claude Code agent. The agent reads a legal matter and its documents,
then produces files such as a Word report or an Excel workbook. Harbor collects these
files for a separate verifier running the original LAB evaluator.

## Prepare a baseline

Install Hermit, Harbor 0.25.0 and Docker with BuildKit. Use a local Linux AMD64 or ARM64
Docker daemon. Follow the [example README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/harvey_lab)
to check out the pinned catalog, fetch only the documents you need and build the images.
The checkout must remain available to Docker because each task binds its own inputs
read-only. The 37 selected Firm Knowledge tasks reuse a single document tree.

Start with the README's single-task example. The solver needs its own login.
Single grading uses an Anthropic API key in `LAB_ANTHROPIC_API_KEY`. Dual grading
also requires `LAB_OPENAI_API_KEY`. These keys go to the verifier. SDK requests can
incur charges even when the solver uses a subscription. Check the keys before starting.
A grading failure can consume a solver run and leave the task unscored.

## Evaluate and interpret results

The example defines a seeded 300-task subset of 2,010 matters with 60 train, 30
validation and 210 test tasks. Related scenarios stay together. Firm Knowledge appears
only in test to measure transfer to an unseen document collection.

After preparing the entire subset with the Codex profile and dual grading, the
following command evaluates **all 210 test tasks** without an adapter.

```bash
hermit eval --config examples/harvey_lab/baseline/codex.yaml --adapter none
```

The full benchmark is all 2,010 matters, listed in `utils/splits/all.txt`. The
[README](https://github.com/Infini-AI-Lab/hermit/tree/main/examples/harvey_lab#full-benchmark)
shows how to fetch and prepare them, and what a run costs. Its score is a separate result from
the subset's. An adapter trained on the subset is evaluated on `utils/splits/heldout.txt`, the
1,856 matters that share no scenario or input file with its training and validation tasks.

For Claude Code, prepare the Claude profile and use `baseline/claude.yaml` in the
same example. Keep raw trials and verifier data private. Summarize one grading
protocol at a time with `python -m examples.harvey_lab.utils.metrics /path/to/results.jsonl`.

A single judge awards one only if every criterion passes. Dual grading averages two
such scores. Report scoring coverage alongside the all-pass mean and criterion rates.
The macro rate weights tasks equally, while the pooled rate weights individual
criteria equally. Unscored evaluation rows lower coverage and are excluded from these rates.
Hermit's own mean includes recorded zeros for errors. Report the experimental Codex
subscription protocol separately from SDK scores.
