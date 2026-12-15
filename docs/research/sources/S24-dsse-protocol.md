# Extract: S24-dsse-protocol

Quoted verbatim from the stored markdown of this source.

> Functions: * PAE() is the "Pre-Authentication Encoding", where parameters `type` and `body` are byte sequences: ```none PAE(type, body) = "DSSEv1" + SP + LEN(type) + SP + type + SP + LEN(body) + SP + body + = concatenation SP = ASCII space [0x20] "DSSEv1" = ASCII [0x44, 0x53, 0x53, 0x45, 0x76, 0x31] LEN(s) = ASCII decimal encoding of the byte length of s, with no leading zeros ``` * Sign() is an a

- locator: markdown, whitespace-normalised text starting at character 1840 (line 1)

> SIGNATURE = Sign(PAE(UTF8(PAYLOAD_TYPE), SERIALIZED_BODY)) ``` Parameters: Name | Type | Required | Authenticated --------------- | ------ | -------- | ------------- SERIALIZED_BODY | bytes | Yes | Yes PAYLOAD_TYPE | string | Yes | Yes KEYID | string | No | No * SERIALIZED_BODY: Arbitrary byte sequence to be signed.

- locator: markdown, whitespace-normalised text starting at character 309 (line 1)
