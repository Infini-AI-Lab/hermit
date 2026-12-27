# Rebuilding the six visual QA smoke cases

Paths are relative to Hermit’s `examples/harbor_benchmarks/` directory. The inputs below are local, ignored by Git and intended only to test the pipeline. Obtain them under the upstream dataset terms. No signed asset URLs or reference answers are needed in this document.

## ChartQA

Use the [original ChartQA Dataset directory](https://github.com/vis-nlp/ChartQA/tree/main/ChartQA%20Dataset). Take zero-based row 0 from each split's human-written JSON array and the image named by its `imgname`. Preserve the original query and label. Under `.local/vision/chartqa/` use these files.

| Harbor task ID | Source and local annotation | Source and local image |
|---|---|---|
| chartqa-train-human-000000 | train/train_human.json | train/png/10095.png |
| chartqa-val-human-000000 | val/val_human.json | val/png/3887.png |
| chartqa-test-human-000000 | test/test_human.json | test/png/41699051005347.png |

Save the train and test rows as single-element JSON arrays. The original smoke directory kept the full 960-row validation annotation and only the required validation image. Keep the three-task limit when using that partial export. Saving just row 0 of validation as a one-element array also produces the same three tasks.

## DocVQA

Use [HuggingFaceM4/DocumentVQA](https://huggingface.co/datasets/HuggingFaceM4/DocumentVQA), configuration `default`. The original smoke picked two different training documents from the [first ten training rows](https://datasets-server.huggingface.co/rows?dataset=HuggingFaceM4%2FDocumentVQA&config=default&split=train&offset=0&length=10) and the [first validation row](https://datasets-server.huggingface.co/rows?dataset=HuggingFaceM4%2FDocumentVQA&config=default&split=validation&offset=0&length=1). Select by `questionId` if row order changes. The paths in this table are under `.local/vision/docvqa_png/`.

| Harbor task ID | Original split | questionId | docId | UCSF ID / page | Local image | Hermit split |
|---|---|---:|---:|---|---|---|
| docvqa-337 | train | 337 | 279 | xnbl0037 / 1 | train/documents/337.png | train |
| docvqa-339 | train | 339 | 280 | mxcj0037 / 1 | train/documents/339.png | val |
| docvqa-49153 | validation | 49153 | 14465 | pybv0228 / 81 | val/documents/49153.png | test |

1. Read the selected objects from `rows[].row` in the dataset server responses. Fetch the image at each `row["image"]["src"]` while the temporary URL is valid. These previews were JPEG files. For the smoke run, Pillow 11.3.0 decoded each file using `Image.open(source).convert("RGB").save(destination, format="PNG")`.
2. Replace the row's `image` object with the string `documents/<questionId>.png`, relative to the annotation file. Keep the other fields, including `answers`.
3. Write `train/train_v1.0.json` with a `data` array containing 337 and 339 in order. Write `val/val_v1.0.json` with `dataset_split` set to `val` and a `data` array containing 49153. The converter reserves one of the two training documents for development. The labelled official validation example serves as the local holdout.

## Rebuild and check

Use fresh output directories after project setup. The last command requires Docker and replaces the model response with a deterministic reference answer.

```sh
.local/hermit-env/bin/python bench.py chartqa --source .local/vision/chartqa --limit 3 --out .local/vision/rebuilt/chartqa
.local/hermit-env/bin/python bench.py docvqa --source .local/vision/docvqa_png --limit 3 --out .local/vision/rebuilt/docvqa
LITELLM_LOCAL_MODEL_COST_MAP=True .local/hermit-env/bin/python checks/vision_rollout.py .local/vision/rebuilt/chartqa .local/vision/rebuilt/docvqa
```

The downloads used public branch and dataset references without pinned revisions. Compare the three ID assignments above and the following image SHA-256 values to detect upstream changes or differences in PNG compression. Full dataset counts and model accuracy cannot be inferred from these cases.

| Task | SHA-256 of local PNG |
|---|---|
| chartqa-train-human-000000 | `3154fa367ae411f891b49c813467e41dadf57c603a2e315723eaef9a1564d8a5` |
| chartqa-val-human-000000 | `c930a8cb4fbf8016e8d64dc0fdcd69ca32c3691daea8113f976bd96652fd44b1` |
| chartqa-test-human-000000 | `b3e669137984fe0dbcec29355262e1c39286466f771d4689cf42c73126507950` |
| docvqa-337 | `c456493b0952c6b409f7f042135f15c1cdff3c683d457cbd041905c4bee0a5b8` |
| docvqa-339 | `4a26931ba5b593397cab9fc1d2179899fba1f7f12af381e0b5102525d394b5f5` |
| docvqa-49153 | `594414a39400ec88315e007feef3467dec6cdfc543183af2b1c63a4e81156824` |
