# Extract: S42-ccache

Quoted verbatim from the stored markdown of this source.

> they will share cache hits because the rewritten command lines will be identical: # Current working directory: /home/bob/stuff/project1/build # With "base_dir = /home" or "base_dir = /home/bob": gcc -I/usr/include/example -I../../project2/include -c ../src/example.c Without base_dir there will be a cache miss since the absolute paths will differ.

- locator: markdown, whitespace-normalised text starting at character 18470 (line 1)

> che to relax some checks in order to increase the hit rate. Available values (separated by whitespace or comma): clang_index_store Use case: Xcode projects with varying index store paths. Effect: Ignores the -index-store-path and -index-unit-output-path options when hashing. Trade-off: Index won’t update correctly on cache hits. file_stat_matches Use case: When file content checking is too slow.

- locator: markdown, whitespace-normalised text starting at character 40070 (line 1)
