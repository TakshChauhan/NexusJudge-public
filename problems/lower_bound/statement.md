# Lower bound queries

Given a non-decreasing array `a_1 … a_n` and `q` queries `x`, print for each query the smallest index `i`
(1-based) with `a_i ≥ x`, or `n + 1` if there is none.

**Input.** The first line has `n q`. The second line has `a_1 … a_n`. The third line has `x_1 … x_q`.

**Output.** `q` lines, one answer each.

**Constraints.** `1 ≤ n, q ≤ 200000`, `a_1 ≤ a_2 ≤ … ≤ a_n`, `|a_i|, |x_j| ≤ 10^9`.

**Example.** Input `5 3` / `1 2 2 4 7` / `2 5 8` → output `2` / `5` / `6`.
