# Adaptive file selection

Run from the workspace root. Each command prints an ordered prefix of regular filenames without changing the source directory.

    uv run --locked art-filter folder --distance ncd --candidate-size 10 --seed 42
    uv run --locked art-filter folder --distance word_2gram --candidate-size all --references selective --labels ratios.json --threshold 0.5 --limit 20
    uv run --locked --extra bbh art-filter folder --distance sbert

Keep ratios.json outside the pool, e.g. `{"a.txt":1,"b.txt":0.33}`. Full references include every selected file. Selective references include files at or above the threshold. Uniform ties include the initial choice. Each step maximizes minimum distance to references over a fresh sample without replacement.

NCD uses XZ preset 6 on candidate bytes followed by reference bytes. char_2gram and word_2gram use UTF-8 character or whitespace-token counts with cosine distance. sbert uses CPU all-MiniLM-L6-v2 at fa97f6e7cb1a59073dff9e6b13e2715cf7475ac9. Supply both --model and --revision for a different model. Download weights once before offline use.

```python
from art_filter import select
from art_filter.distances import prepare

items = {"a": b"first", "b": b"second"}
distance = prepare(items, "ncd")
def execute(key):
    return float(items[key].startswith(b"f"))

order = list(select(list(items), distance, feedback=execute, references="selective"))
```

The callback executes once per selected ID before yielding. Reuse the prepared distance for repeated draws on unchanged data. Memoized pairs can occupy quadratic space.
