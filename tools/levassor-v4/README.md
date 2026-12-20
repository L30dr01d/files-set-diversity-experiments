# Levassor v4

`levassor_v4.score(files_dir)` returns diversity in [0, 1]. It ignores empty
files and scores fewer than two distinct contents as zero.

Compare sets of distinct 16-byte windows using cosine similarity. Take the
root mean square (generalized mean with p = 2) across distinct file pairs
so a few near-duplicates weigh more than with an arithmetic mean.

    score = (1 − RMS)⁵ × min(f, (1 + f⁸) / 2)

Here f is the fraction of nonempty files with unique content, counting each
content once. Adding copies can only lower or preserve the score. The fifth
power keeps typical SystemVerilog sets near midscale.

Use all pairs up to 32,768, then a fixed uniform sample without replacement.
Rare near-duplicates can be missed. Random removal can raise the score as
duplicate pairs disappear.
