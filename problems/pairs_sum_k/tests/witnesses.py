"""Big witness inputs, built at test time instead of committed (trusted code; see nexus/problem.py)."""

N = 200_000
ANTIHASH_PRIME = 42043  # libstdc++'s bucket count for 20754..42043 keys (measured, see bugs.yaml antihash)


def _antihash() -> str:
    vals = [k * ANTIHASH_PRIME for k in range(-20000, 20000)]
    return f"{N} 0\n{' '.join(str(vals[i % len(vals)]) for i in range(N))}\n"


WITNESSES = {
    "06_witness_count_overflow": lambda: f"{N} 0\n{' '.join(['0'] * N)}\n",
    "07_witness_count_product": lambda: f"50000 0\n{' '.join(['0'] * 50000)}\n",
    "08_witness_antihash": _antihash,
}
