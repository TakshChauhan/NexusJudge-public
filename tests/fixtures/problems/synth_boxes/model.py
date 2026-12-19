# Items: ("n", n) and ("k", k), once each.


def parse(text: str) -> list:
    n, k = (int(t) for t in text.split())
    return [("n", n), ("k", k)]


def render(items: list) -> str:
    v = dict(items)
    if len(items) != 2 or set(v) != {"n", "k"}:
        raise ValueError("n and k must appear exactly once")
    return f"{v['n']}\n{v['k']}\n"
