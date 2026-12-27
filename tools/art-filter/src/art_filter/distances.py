"""Prepare one set of features and memoize directed pair distances."""

import lzma
import math
from collections import Counter
from collections.abc import Callable, Mapping
from functools import cache, lru_cache

import numpy as np

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REV = "fa97f6e7cb1a59073dff9e6b13e2715cf7475ac9"
METRICS = ("ncd", "word_2gram", "char_2gram", "sbert")


@lru_cache(maxsize=1)
def _encoder(model: str, revision: str):
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError("Install art-filter[embeddings] or the bbh extra") from exc
    return SentenceTransformer(model, revision=revision, device="cpu")


def encode(texts: list[str], *, model: str = MODEL, revision: str = REV) -> np.ndarray:
    encoder = _encoder(model, revision)
    return encoder.encode(texts, convert_to_numpy=True, show_progress_bar=False)


def prepare(
    items: Mapping[str, bytes], metric: str, *, vectors: Mapping[str, np.ndarray] | None = None
) -> Callable[[str, str], float]:
    if metric == "ncd":

        def size(x):
            return len(lzma.compress(x, preset=6))

        lengths = {k: size(x) for k, x in items.items()}

        @cache
        def ncd(i, j):
            a, b = lengths[i], lengths[j]
            return (size(items[i] + items[j]) - min(a, b)) / max(a, b)

        return ncd

    texts = {k: v.decode("utf8") for k, v in items.items()}
    if metric == "sbert":
        if vectors is None:
            vectors = dict(zip(texts, encode(list(texts.values())), strict=True))
        normalized = {}
        for k, vector in vectors.items():
            v = np.asarray(vector, dtype=float)
            normalized[k] = v / (np.linalg.norm(v) or 1)

        @cache
        def cosine(i, j):
            return float(1 - normalized[i] @ normalized[j])

        return cosine

    if metric not in ("char_2gram", "word_2gram"):
        raise ValueError(f"unknown metric {metric}")
    counts = {}
    norms = {}
    for key, text in texts.items():
        tokens = text.split() if metric == "word_2gram" else text
        counts[key] = Counter(zip(tokens, tokens[1:]))
        norms[key] = sum(v * v for v in counts[key].values())

    @cache
    def bigrams(i, j):
        if not norms[i] or not norms[j]:
            return float(norms[i] != norms[j])
        dot = sum(v * counts[j][k] for k, v in counts[i].items())
        return 1 - dot / math.sqrt(norms[i] * norms[j])

    return bigrams
