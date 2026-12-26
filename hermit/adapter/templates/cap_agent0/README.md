# CaP-Agent0 skill library

The adapter of CaP-Agent0, the agentic harness of CaP-X (arXiv:2603.22435, §4.1;
[capgym/cap-x](https://github.com/capgym/cap-x)): its automatically synthesized skill library, Python functions the
coding agent's programs call. The acting agent (`hermit.agent.evolver.methods.cap_agent0.actor:CapAgent0Actor`) lists
the functions' signatures and docstrings after the API documentation of its prompt, as cap-x lists its synthesized
skills among the API's functions, and runs their code before every program in the cap-harness engine. The `cap_agent0`
Evolver writes the library: the functions that recur in successful programs, curated by the run's model with cap-x's
skill-library prompt. See docs/methods/cap_agent0.md.
