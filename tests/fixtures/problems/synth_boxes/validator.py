from nexus.inputs import check_range, ints, take


def validate(text: str) -> None:
    v = ints(text)
    take(v, 2, "n k")
    check_range("n", v[0], 1, 2 * 10**9)
    check_range("k", v[1], 1, 2 * 10**9)
