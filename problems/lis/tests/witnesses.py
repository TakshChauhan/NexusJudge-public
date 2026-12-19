"""Big witness inputs, built at test time instead of committed (trusted code; see nexus/problem.py)."""

N = 200_000

WITNESSES = {
    "08_witness_increasing_big": lambda: f"{N}\n{' '.join(map(str, range(1, N + 1)))}\n",
}
