# Items are (l, r) intervals; n is derived.


def parse(text: str) -> list:
    v = [int(t) for t in text.split()]
    n = v[0]
    return [(v[1 + 2 * i], v[2 + 2 * i]) for i in range(n)]


def render(items: list) -> str:
    return f"{len(items)}\n" + "".join(f"{l} {r}\n" for l, r in items)
