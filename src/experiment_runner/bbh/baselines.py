from lzma import FILTER_LZMA2, FORMAT_RAW, compress


def tsdm(items: dict[str, bytes]) -> list[str]:
    """Panhard DPI minimizes 1 - remaining_size / current_size."""
    keys = sorted(items)
    removed = []
    filters = [dict(id=FILTER_LZMA2, preset=6)]

    def size_without(i):
        data = b"".join(items[j] for j in keys if i != j)
        return len(compress(data, format=FORMAT_RAW, filters=filters))

    while len(keys) > 2:
        victim = max(keys, key=size_without)
        keys.remove(victim)
        removed.append(victim)
    return keys + removed[::-1]
