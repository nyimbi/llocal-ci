# Extract: S10-intoto-statement

Quoted verbatim from the stored markdown of this source.

> The Statement is the middle layer of the attestation, binding it to a particular subject and unambiguously identifying the types of the [Predicate]. ## Schema ```jsonc { "_type": "https://in-toto.io/Statement/v1", "subject": [ { "name": "<NAME>", "digest": {"<ALGORITHM>": "<HEX_VALUE>"} }, ... ], "predicateType": "<URI>", "predicate": { ...

- locator: markdown, whitespace-normalised text starting at character 32 (line 1)

> ## Schema ```jsonc { "_type": "https://in-toto.io/Statement/v1", "subject": [ { "name": "<NAME>", "digest": {"<ALGORITHM>": "<HEX_VALUE>"} }, ... ], "predicateType": "<URI>", "predicate": { ... } } ``` ## Fields The Statement is represented as a [JSON] object with the following fields. Additional [parsing rules] apply.

- locator: markdown, whitespace-normalised text starting at character 181 (line 1)
