"""Big witness inputs, built at test time instead of committed (trusted code; see nexus/problem.py)."""

N = 200_000

WITNESSES = {
    "06_witness_reversed_big": lambda: f"{N}\n{' '.join(map(str, range(N, 0, -1)))}\n",
}
