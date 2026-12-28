import pytest

from spreadem import Batch, Item, build_matrix, pack


@pytest.mark.parametrize("times,sizes", [
    ([300] * 12, [12]), ([1] * 13, [12, 1]), ([1800] * 2, [2]),
    ([1500, 1500, 420, 180], [4]), ([3601, 0], [1, 1]), ([], []),
])
def test_boundaries(times, sizes):
    items = [Item("a", str(i)) for i in range(len(times))]
    batches = pack(items, {item.id: t for item, t in zip(items, times)})
    assert [len(b.ids) for b in batches] == sizes
    assert sum(b.seconds for b in batches) == sum(times)


def test_group_isolation():
    items = [Item("b", "x"), Item("a", "y"), Item("a", "x"), Item("a", "z")]
    expected = [Batch("a", ("x", "y"), 3600), Batch("a", ("z",), 1800), Batch("b", ("x",), 1800)]
    assert pack(items, {}) == pack(items[::-1], {}) == expected
    with pytest.raises(ValueError):
        pack(items * 2, {})
    for bad in (Item("", "x"), Item("a", " ")):
        with pytest.raises(ValueError):
            pack([bad], {})
    for value in (-1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            pack(items, {"x": value})


def test_limit_after_packing():
    items = [Item("a", str(i)) for i in range(257)]

    def matrix(seconds):
        return build_matrix([{"id": b.ids[0]} for b in pack(items, {i.id: seconds for i in items})])

    assert len(matrix(1)["include"]) == 22
    with pytest.raises(ValueError, match="256"):
        matrix(3601)
