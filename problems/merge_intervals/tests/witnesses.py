"""Big witness inputs, built at test time instead of committed (trusted code; see nexus/problem.py)."""

N = 200_000

WITNESSES = {
    # 2e5 disjoint intervals with 7-digit coordinates: ~3.2 MB of output, past out_buffer's 2 MiB.
    "06_witness_big_output": lambda: f"{N}\n" + "".join(f"{10 * i + 1000000} {10 * i + 1000001}\n"
                                                       for i in range(N)),
}
