# Extract: S14-nix-store

Quoted verbatim from the stored markdown of this source.

> A store object consists of A file system object as data A set of store paths as references to store objects ### References Store objects can refer to both other store objects and themselves. References from a store object to itself are called self-references. Store objects and their references form a directed graph, where the store objects are the vertices, and the references are the edges.

- locator: markdown, whitespace-normalised text starting at character 347 (line 1)

> The references of a store object — the set of store paths called the references — is a field of a store object, and thus intrinsic by definition. Regardless of what store contains the store object in question, and what else that store may or may not contain, the references are the same.

- locator: markdown, whitespace-normalised text starting at character 2214 (line 1)
