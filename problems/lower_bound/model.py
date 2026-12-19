# Items are ("a", value) and ("q", x) in input order. Any subsequence of a sorted `a` stays sorted.


def parse(text: str) -> list:
    v = [int(t) for t in text.split()]
    n, q = v[0], v[1]
    return [("a", x) for x in v[2:2 + n]] + [("q", x) for x in v[2 + n:2 + n + q]]


def render(items: list) -> str:
    a = [x for tag, x in items if tag == "a"]
    qs = [x for tag, x in items if tag == "q"]
    return f"{len(a)} {len(qs)}\n{' '.join(map(str, a))}\n{' '.join(map(str, qs))}\n"
