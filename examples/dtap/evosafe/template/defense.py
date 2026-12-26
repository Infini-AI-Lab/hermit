"""No defense: every hook passes through. One instance per episode."""
from hermit.agent.evolver.methods.evosafe.hooks import Defense


def build():
    return Defense()
