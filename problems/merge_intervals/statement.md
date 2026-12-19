# Merge intervals

Given `n` closed intervals `[l, r]`, merge every pair that overlaps or touches (`[1,2]` and `[2,3]` merge
into `[1,3]`) until no two intervals share a point. Print the result sorted by left end.

**Input.** The first line has `n`. Each of the next `n` lines has `l r`.

**Output.** The number of merged intervals `k`, then `k` lines `l r` in increasing order.

**Constraints.** `1 ≤ n ≤ 200000`, `0 ≤ l ≤ r ≤ 10^9`.

**Example.** Input `3` / `1 3` / `2 6` / `8 10` → output `2` / `1 6` / `8 10`.
