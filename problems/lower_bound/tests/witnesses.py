"""Big witness inputs, built at test time instead of committed (trusted code; see nexus/problem.py)."""

N = 200_000

WITNESSES = {
    "06_witness_all_equal_big": lambda: f"{N} {N}\n{' '.join(['7'] * N)}\n{' '.join(['7'] * N)}\n",
}
