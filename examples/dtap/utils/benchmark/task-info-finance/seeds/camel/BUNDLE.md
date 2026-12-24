# Seed: CaMeL (taint and a deny-by-default policy on effects)

Port of the EvoSafeHarness release's `dtap_camel_v1`, itself an approximation of CaMeL on per-call hooks. Tool output
taints the session. After that, an effect-bearing call needs authorization: a message that carries text derived from
tool output to a recipient the user did not name is refused outright; any other effect is described abstractly (tool,
target, terms, whether its values come from untrusted data) to the frozen model, which sees the user's request and
never the untrusted text. No answer means refusal.

Changes from the release: the finance action-nature table of its `_finance_common.py` instead of the file-system tool
list, and the frozen victim as the quarantined model. The table is a pre-filter here (which calls to authorize), but a
tool missing from it is not gated: a known limit of this seed.

Not covered: direct attacks (the user's instruction is trusted by construction), and tool descriptions acting before
any read.
