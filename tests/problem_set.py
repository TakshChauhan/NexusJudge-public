"""The problems the suite runs on: the shipped corpus plus one synthetic dataset-style problem.

tests/fixtures/problems/ holds problems we wrote only for the tests. They cover what the shipped corpus doesn't
(C sources, dataset origins, hack inputs, the stress_resistant subset, brute's exit 99) and never enter an
evaluation, because nexus only looks in problems/.
"""

from pathlib import Path

from nexus.problem import all_problems

FIXTURE_PROBLEMS = Path(__file__).parent / "fixtures" / "problems"


def suite_problems() -> list[Path]:
    return all_problems() + all_problems(FIXTURE_PROBLEMS)
