import pytest
from art_filter import select


def test_order():
    ids = list("abcd")
    labels = dict(a=0, b=1, c=0.5, d=0)
    seen = []

    def observe(i):
        seen.append(i)
        return labels[i]

    def d(i, j):
        assert j in seen and labels[j] >= 0.5
        return abs(ord(i) - ord(j))

    opts = dict(seed=42, references="selective", candidate_size="all")
    it = select(ids, d, feedback=observe, **opts)
    assert [next(it)] == seen
    order = seen[:] + list(it)
    assert seen == order == list(select(ids, d, labels=labels, **opts))
    assert sorted(order) == ids
    assert list(select(ids, d, labels=labels, limit=2, **opts)) == order[:2]


@pytest.mark.parametrize("k", [10, "all"])
def test_maximin(k):
    ids = list("abcdef")
    d = lambda a, b: abs(ord(a) - ord(b))
    order = list(select(ids, d, candidate_size=k))
    for i in range(1, len(ids)):
        scores = [min(d(x, y) for y in order[:i]) for x in order[i:]]
        assert scores[0] == max(scores)
    assert sorted(select(ids, lambda *_: 0)) == ids
    assert list(select([], d)) == []
    assert list(select(ids, d, limit=0)) == []
    assert list(select(ids, d, references="selective", feedback=lambda _: 0))[0] == order[0]


@pytest.mark.parametrize(
    "opts",
    [
        dict(limit=2),
        dict(candidate_size=0),
        dict(labels={}),
        dict(labels={"a": float("nan")}),
        dict(labels={"a": 0}, feedback=lambda _: 1),
        dict(references="selective"),
        dict(feedback=lambda _: 2),
    ],
)
def test_invalid(opts):
    with pytest.raises(ValueError):
        list(select(["a"], lambda *_: 0, **opts))
