# Extract: S29-sarif-schema

Quoted verbatim from the stored markdown of this source.

> "Static Analysis Results Format (SARIF) Version 2.1.0 JSON Schema", "id": "https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/schemas/sarif-schema-2.1.0.json", "description": "Static Analysis Results Format (SARIF) Version 2.1.0 JSON Schema: a standard format for the output of static analysis tools.", "additionalProperties": false, "type": "object", "properties": { "$schema": { "descriptio

- locator: markdown, whitespace-normalised text starting at character 65 (line 1)

> "runs": { "description": "The set of runs contained in this log file.", "type": [ "array", "null" ], "minItems": 0, "uniqueItems": false, "items": { "$ref": "#/definitions/run" } }, "inlineExternalProperties": { "description": "References to external property files that share data between runs.", "type": "array", "minItems": 0, "uniqueItems": true, "items": { "$ref": "#/definitions/externalPropert

- locator: markdown, whitespace-normalised text starting at character 681 (line 1)
