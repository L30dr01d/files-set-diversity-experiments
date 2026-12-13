# Levassor v2

Call `levassor_v2.score(files_dir)` with a directory path. Each file contributes
each distinct 16-byte shingle once, following the original Levassor rules.

Let D be the original Levassor score. For each sampled shingle count the number
of files containing it, f. Let R be the mean of 1/f across the sample.
The score is `min(1.5 * D, 0.75 * D + 0.25 * R)`. The cap limits the reward
for small changes to otherwise identical files. Size bias can still remain.

Both components share one pass over the shingle hashes. Whenever more than
8,192 frequencies are tracked, halve the hash threshold until the sample fits.
The retained hashes have exact file counts, while R estimates the full mean.
An empty sample falls back to D. Files with no shingles contribute nothing.
