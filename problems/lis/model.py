# Items are the array values; n is derived.


def parse(text: str) -> list:
    v = [int(t) for t in text.split()]
    return v[1:1 + v[0]]


def render(items: list) -> str:
    return f"{len(items)}\n{' '.join(map(str, items))}\n"
