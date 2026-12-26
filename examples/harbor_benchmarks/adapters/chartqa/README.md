# ChartQA

Use the [ChartQA dataset](https://github.com/vis-nlp/ChartQA/tree/main/ChartQA%20Dataset), either the checkout or its `ChartQA Dataset` directory. Extracted input follows this layout.

```text
train/
  png/<imgname>
  train_human.json
  train_augmented.json
val/
  png/<imgname>
  val_human.json
  val_augmented.json
test/
  png/<imgname>
  test_human.json
  test_augmented.json
```

Every annotation file is a JSON array with `imgname`, `query`, and `label` per row. Partial exports can omit annotation files. Each task ID identifies the split, source and zero-based annotation index in the supplied export. Keep the original file order to preserve IDs. A cap applies to the total tasks, cycling through splits, and each split alternates human and augmented items.

The [official release](https://github.com/vis-nlp/ChartQA/tree/044eabfc306abfe9340c5741f0093aefc5973d06/ChartQA%20Dataset)
contains 16 byte-identical images shared across splits under different filenames.
These affect 31 training, 14 validation and 21 test questions. Nine image/question
pairs repeat verbatim across splits, six between train and validation and three
between train and test. The converter preserves the published partitions and
rejects cross-split reuse outside the [known PNG SHA-256 and task IDs](overlap.json).
Only one of these 66 questions occurs in the default sample, a test question.
For `--full`, disclose the overlap and avoid claims of image-disjoint generalization.

The verifier uses the [Pix2Struct relaxed accuracy convention](https://github.com/google-research/pix2struct/blob/main/pix2struct/metrics.py). Numerical predictions may differ from a nonzero reference by up to 5% relative error, including the boundary. Percentages are converted to fractions. Text and zero-valued references use a case-insensitive exact match after trimming surrounding whitespace. Report the mean reward over questions and use the `subset` metadata to break out human and augmented scores.

See the [shared image, Docker, answer and scoring contract](../document_qa/README.md).
