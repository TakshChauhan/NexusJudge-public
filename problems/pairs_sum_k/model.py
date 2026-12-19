# Items: ("k", k) once, then ("a", value) per element. Dropping the k item makes render fail,
# which the shrinker treats as "not failing".


def parse(text: str) -> list:
    v = [int(t) for t in text.split()]
    n, k = v[0], v[1]
    return [("k", k)] + [("a", x) for x in v[2:2 + n]]


def render(items: list) -> str:
    ks = [x for tag, x in items if tag == "k"]
    if len(ks) != 1:
        raise ValueError("k must appear exactly once")
    a = [x for tag, x in items if tag == "a"]
    return f"{len(a)} {ks[0]}\n{' '.join(map(str, a))}\n"
