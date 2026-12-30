"""Hypothesis budgets: the PR run and the nightly run.

PR run (no option): Hypothesis' own settings — 100 examples per property, or
the PR budget a test asks for through `examples(n)`. On CI, Hypothesis loads
its built-in `ci` profile by itself (derandomized: a PR run is reproducible).
Elsewhere, its `default` profile, without the two limits in real time that `ci`
does not have either (see below).

Nightly run (`pytest --hypothesis-profile=nightly`, job `fuzz` of
nightly.yml): `NIGHTLY_FACTOR` times the examples of every property, a new
random seed every night, no deadline, and the blob that replays a failure
printed with it.

An explicit `@settings(max_examples=n)` wins over the loaded profile, so a
test that pinned `n` would never grow at night. A test that needs its own PR
budget passes it through `examples(n)` instead, which scales with the profile.

Imported by conftest.py: the profile must be registered before the Hypothesis
pytest plugin loads it.
"""
from __future__ import annotations

from hypothesis import HealthCheck, settings

# 20x keeps the nightly step under its 20 min: the PR run of all properties
# takes ~45 s, a third of it in the PDF extraction property.
NIGHTLY_FACTOR = 20

# Hypothesis' default `max_examples`: the budget of a property in a PR run.
_PR_MAX_EXAMPLES = 100

# A property says what the code answers, not how fast: `default` alone failed it
# after 200 ms for one example (`deadline`), or 1 s to make its first inputs
# (`too_slow`), which a loaded machine takes with the code unchanged. That failed
# the clean run of scripts/mutate_diff.py, before any mutant. Registered again
# under its name, the profile in use follows; `ci`, loaded on CI, stays as it is.
settings.register_profile(
    "default",
    settings.get_profile("default"),
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)

settings.register_profile(
    "nightly",
    max_examples=_PR_MAX_EXAMPLES * NIGHTLY_FACTOR,
    deadline=None,
    derandomize=False,
    database=None,
    print_blob=True,
    suppress_health_check=[HealthCheck.too_slow],
)


def examples(pr_budget: int) -> int:
    """`max_examples` for a property whose PR budget is `pr_budget`.

    Read when the test module is imported, after the plugin loaded the profile:
    `pr_budget` under the default and `ci` profiles, `pr_budget * NIGHTLY_FACTOR`
    under `nightly`.
    """
    return max(1, pr_budget * settings.default.max_examples // _PR_MAX_EXAMPLES)
