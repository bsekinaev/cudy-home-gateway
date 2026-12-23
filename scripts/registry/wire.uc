'use strict';
// Narrow ASCII fixture transport. No JSON escaping or free-form strings by design.
import * as fs from 'fs';
function stripped(s) {
    let chunks = split(s, '"');
    for (let i = 0; i < length(chunks); i += 2)
        chunks[i] = replace(chunks[i], /[ \t\r\n]/g, '');
    return join('"',chunks);
}
export function read_fixture() {
    try {
        let raw = fs.stdin.read(65537);
        if (type(raw) != 'string' || length(raw) > 65536 || !length(raw) ||
            match(raw,/[^A-Za-z0-9_.{}\[\]":, \t\r\n-]/)) return null;
        // Bound parser depth before decoding; bracket characters are forbidden inside labels/refs.
        let level = 0, quoted = false;
        for (let i = 0; i < length(raw); i++) {
            let c = substr(raw,i,1);
            if (c == '"') quoted = !quoted;
            else if (!quoted && (c == '{' || c == '[')) { if (++level > 12) return null; }
            else if (!quoted && (c == '}' || c == ']')) { if (--level < 0) return null; }
        }
        if (quoted || level != 0) return null;
        let f = json(raw);
        // Decoder may accept duplicate keys/comments/trailing data. Lossless text
        // roundtrip (outside-string whitespace only) rejects ambiguous encodings.
        return stripped(sprintf('%J',f)) === stripped(raw) ? f : null;
    } catch (e) { return null; }
};
