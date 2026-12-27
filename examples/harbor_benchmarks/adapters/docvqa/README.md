# Single-page DocVQA

Use the [DocVQA single-page dataset](https://www.docvqa.org/datasets/docvqa). Provide the extracted train and validation files. Paths in each row are resolved relative to its annotation file.

```text
train/
  train_v1.0.json
  documents/<page>.png
val/
  val_v1.0.json
  documents/<page>.png
```

Each annotation file contains a `data` array. Every item has a numeric `questionId`, a `question`, the relative `image` filename, an `answers` array and either `ucsf_document_id` or `docId`. Flat exports with both JSON files at the root and relative image paths work too. Official unlabelled test pages are excluded.

The local RSI split keeps complete documents together. First discard every training row whose document ID occurs in the labelled validation set, including other pages of those documents. Sort the remaining training document identifiers by SHA-256, then take the first 10% rounded down (at least one if two or more documents exist) as development validation. The remaining training documents supply examples for evolution. All official validation rows form the local test holdout. This is a local validation score. An official test score requires separate evaluation against private labels. The original annotation split is recorded in task metadata. A smoke limit samples train, validation and test in rotation.

Each task earns the best [Pix2Struct ANLS](https://github.com/google-research/pix2struct/blob/main/pix2struct/metrics.py) over accepted answers. Normalize surrounding whitespace and case, then use one minus Levenshtein distance divided by the longer string length. Normalized distance **at or above 0.5** receives zero. Report mean reward, as partial credit matters.

See the [shared image, Docker, answer and scoring contract](../document_qa/README.md).
