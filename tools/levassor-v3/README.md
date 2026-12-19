# Levassor v3

`levassor_v3.score(files_dir)` takes a directory path and estimates the mean
of **(1 − Jaccard similarity)⁴** over unordered file pairs. Each file contributes
its distinct 16-byte windows, or one window for a shorter nonempty file.
The score ranges from 0 for identical files to 1 for disjoint windows.
Empty files are ignored. Fewer than two contributing files score 0.
A directory without regular files raises `ValueError`.

Each file gets 256 groups of four fixed MinHash permutations. With ideal
independent hashes, all four minima differ with probability (1 − J)⁴.
Inclusion-exclusion counts those pairs using 15 frequency tables per group,
one at a time. Every set size uses the same estimator. Signatures take
8 KiB per file. Work scales linearly with input bytes and file count at
fixed precision.

Uniform random removal preserves the expected pair average. Medians can
fluctuate, especially near two files, where estimates come in steps of
1/256. Copies score zero against one another, but copying an outlier can
raise the average.

## Approaches tried

- Original coverage and frequency compensation favored smaller sets.
- Plain Jaccard often scored above 0.9. Square-root similarity and
  containment improved separation on some sets.
- Five-byte Dice with the closest of eight peers drifted during removal.
  We also tested plain Dice as a control.
- Raising each Jaccard distance to the fourth power widened the range
  while retaining the stability of a pair average.
