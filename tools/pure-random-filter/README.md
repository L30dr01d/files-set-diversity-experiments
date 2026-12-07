# pure-random-filter

Run `pure-random-filter [--seed INTEGER] [--dont-stop] FOLDER` to print the surviving paths. Each invocation draws a uniform stop count between two and the initial file count, inclusive, then removes one randomly chosen file at a time. With `--dont-stop`, removal continues through two files. The source files stay on disk. A fixed seed reproduces the sequence for the same relative filenames.
