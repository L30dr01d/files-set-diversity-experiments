# panhard-filter

Ranks a folder with the vendored `panhard-xz --verbose` and drops the least important file (lowest score for the selected DPI or RNI ranking, with uniform random selection among exact ties). Scoring and ranking are one script run. Source files are not modified. Pass an integer `seed` to `filter_paths` or `filter_dir` to replay a run.

```bash
panhard-filter --ranking dpi path/to/folder
panhard-filter --ranking rni --dont-stop path/to/folder
```

Without `--dont-stop`, removal stops when the new set's diversity is strictly lower than the previous set. That smaller set is kept. `--dont-stop` continues until 2 files remain. If diversity never falls, both modes stop at 2 files. Kept paths are printed one per line.
