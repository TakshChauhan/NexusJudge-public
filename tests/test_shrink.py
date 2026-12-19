"""ddmin on synthetic predicates (no engine)."""

from nexus.shrink import _split, ddmin


def test_split_sizes():
    assert [len(c) for c in _split(list(range(10)), 3)] == [4, 3, 3]
    assert sum(_split(list(range(7)), 7), []) == list(range(7))


def test_single_culprit():
    items, stats = ddmin(list(range(100)), lambda c: 42 in c)
    assert items == [42] and not stats.exhausted


def test_pair_culprit_keeps_order():
    items, _ = ddmin(list(range(64)), lambda c: 3 in c and 50 in c)
    assert items == [3, 50]


def test_result_is_1_minimal():
    def fails(c):  # fails when the sum of chosen items is >= 100
        return sum(c) >= 100

    items, stats = ddmin([5, 40, 3, 30, 8, 60, 2], fails)
    assert fails(items) and not stats.exhausted
    for i in range(len(items)):
        assert not fails(items[:i] + items[i + 1:]), items


def test_budget_returns_failing_best_so_far():
    items, stats = ddmin(list(range(1000)), lambda c: 7 in c and 993 in c, max_tests=5)
    assert stats.exhausted and stats.tests == 5
    assert 7 in items and 993 in items


def test_each_candidate_tested_once():
    calls = []

    def fails(c):
        calls.append(tuple(c))
        return 1 in c and 6 in c

    _, stats = ddmin(list(range(8)), fails)
    assert len(calls) == len(set(calls)) == stats.tests


def test_values_move_toward_zero():
    from nexus.shrink import minimize_values

    # "Overflow" when the sum exceeds 100. Leaves go left to right: 90 -> 58 (58 + 50 - 7 = 101), 50 can't
    # move, then -7 -> 0 because 58 + 50 + 0 still fails.
    items, stats = minimize_values([90, 50, -7], lambda c: sum(c) > 100)
    assert items == [58, 50, 0] and not stats.exhausted


def test_values_zeroed_when_irrelevant_and_tags_kept():
    from nexus.shrink import minimize_values

    items, _ = minimize_values([("k", 5), ("a", -900), ("a", 33)], lambda c: any(x <= -400 for _, x in c[1:]))
    assert items == [("k", 0), ("a", -400), ("a", 0)]


def test_values_tuple_leaves_and_budget():
    from nexus.shrink import minimize_values

    items, _ = minimize_values([(10, 20)], lambda c: c[0][1] - c[0][0] >= 5)
    assert items == [(0, 5)]
    items, stats = minimize_values([1000, 1000], lambda c: c[0] >= 3, max_tests=4)
    assert stats.exhausted and stats.tests == 4 and items[0] >= 3
