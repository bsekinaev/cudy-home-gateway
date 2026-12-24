'use strict';
// An offline model; deliberately no fs, network, command or device modules.
const ROLES = [ 'MAIN', 'TORRENT', 'REDMI' ];
function shape(v, ks) {
    if (type(v) != 'object' || length(keys(v)) != length(ks)) return false;
    for (let k in ks) if (!(k in v)) return false;
    return true;
}
function within(v, n) { return type(v) == 'int' && v >= 0 && v <= n; }
function token(v, n, re) { return type(v) == 'string' && length(v) <= n && !!match(v, re); }
function locator(v) { return token(v, 32, /^[A-Za-z0-9_]+$/); }
function endpoint(v) {
    if (!token(v, 254, /^[A-Za-z0-9.-]+$/)) return null;
    if (match(v, /^[0-9.]+$/)) {
        let octets = split(v, '.');
        if (length(octets) != 4) return null;
        for (let o in octets)
            if (!token(o, 3, /^(0|[1-9][0-9]*)$/) || int(o) > 255) return null;
        return v;
    }
    v = lc(v);
    if (substr(v, -1) == '.') v = substr(v, 0, length(v) - 1);
    let labels = split(v, '.');
    if (length(v) > 253 || length(labels) < 2 || !match(labels[-1], /^[a-z]+$/)) return null;
    for (let l in labels)
        if (!token(l, 63, /^[a-z0-9]([a-z0-9-]*[a-z0-9])?$/) || substr(l,0,4) == 'xn--')
            return null;
    return v;
}
function identity(v) {
    if (!shape(v, ['source','protocol','endpoint','port','transport','transport_ref','tls','tls_ref','auth_ref']) ||
        !token(v.source, 32, /^src_[a-z][a-z0-9_]*$/) || v.protocol !== 'vless' ||
        !within(v.port, 65535) || v.port < 1 || index(['raw','grpc','xhttp'], v.transport) < 0 ||
        index(['tls','reality'],v.tls) < 0 || !token(v.transport_ref, 32, /^tr_[a-z0-9]+_v[1-9][0-9]{0,3}$/) ||
        !token(v.tls_ref, 32, /^tls_[a-z0-9]+_v[1-9][0-9]{0,3}$/) ||
        !token(v.auth_ref, 32, /^auth_[a-z0-9]+_v[1-9][0-9]{0,3}$/)) return null;
    let host = endpoint(v.endpoint);
    if (host == null) return null;
    // Components exclude '|'; this tuple never leaves the private model.
    return join('|', [v.source, v.protocol, host, v.port, v.transport, v.transport_ref,
                      v.tls, v.tls_ref, v.auth_ref]);
}
function blocked(why) {
    return { report: { schema_version:1, status:'REVIEW', reason:why, roles:[] }, bindings:null };
}
function placeholder(row) {
    return lc(row.locator) == 'examplenode' || endpoint(row.identity.endpoint) == 'passwall2.github' ||
        row.state == 'placeholder' || lc(row.label ?? '') == 'example' || lc(row.label ?? '') == 'examplenode';
}
export function resolve(f) {
    if (!shape(f, ['schema_version','mode','baseline_generation','observed_generation','roles','staged']) ||
        f.schema_version !== 1 || f.mode !== 'synthetic' || !within(f.baseline_generation, 2147483647) ||
        !within(f.observed_generation, 2147483647) || type(f.roles) != 'array' ||
        type(f.staged) != 'array' || length(f.staged) > 64) return blocked('INVALID_INPUT');
    if (f.baseline_generation != f.observed_generation) return blocked('EXTERNAL_DRIFT');
    if (length(f.roles) != length(ROLES)) return blocked('INVALID_ROLES');
    let staged = {}, stageIds = {}, distinct = {}, seenRefs = {}, seenIds = {}, byRole = {};
    let anyPlaceholder = false, ambiguous = false;
    for (let row in f.staged) {
        if (!shape(row, ['role','identity','locator','label','state']) ||
            index(ROLES,row.role) < 0 || !locator(row.locator) ||
            !token(row.label,64,/^[A-Za-z0-9 _.-]+$/) ||
            index(['eligible','revoked','placeholder'],row.state) < 0)
            return blocked('INVALID_INPUT');
        let id = identity(row.identity);
        if (id == null) return blocked('INVALID_INPUT');
        if (placeholder(row)) anyPlaceholder = true;
        if (id in staged || ('l:' + row.locator) in stageIds) ambiguous = true;
        staged[id] = row;
        stageIds['l:' + row.locator] = true;
    }
    // A bad staged collection is not a trusted pool, even when the bad row is unused.
    if (ambiguous) return blocked('AMBIGUOUS');
    if (anyPlaceholder) return blocked('PLACEHOLDER');
    for (let policy in f.roles) {
        if (!shape(policy,['role','active','backups']) || index(ROLES,policy.role) < 0 ||
            type(policy.backups) != 'array' || length(policy.backups) > 8) return blocked('INVALID_INPUT');
        if (policy.role in distinct) return blocked('INVALID_ROLES');
        distinct[policy.role] = policy;
    }
    for (let role in ROLES) {
        let p = distinct[role];
        if (p == null) return blocked('INVALID_ROLES');
        if (!length(p.backups)) return blocked('NO_RESERVE');
        let refs = [p.active];
        for (let b in p.backups) push(refs,b);
        let matches = [];
        for (let ref in refs) {
            if (!shape(ref, ['locator','identity']) || !locator(ref.locator)) return blocked('INVALID_INPUT');
            let id = identity(ref.identity);
            if (id == null) return blocked('INVALID_INPUT');
            if (placeholder(ref)) return blocked('PLACEHOLDER');
            if (id in seenRefs || ('l:' + ref.locator) in seenIds) return blocked('INVALID_ROLES');
            seenRefs[id] = true;
            seenIds['l:' + ref.locator] = true;
            push(matches, {id, previous:ref.locator});
        }
        byRole[role] = matches;
    }
    let bindings = {}, summary = [];
    for (let role in ROLES) {
        let active = null, backup = [], delta = {role, active:'KEEP', backups_changed:0};
        for (let i, ref in byRole[role]) {
            let row = staged[ref.id];
            if (row == null) return blocked('UNMATCHED_RETEST');
            if (row.role != role) return blocked('WRONG_ROLE');
            if (row.state != 'eligible') return blocked('INELIGIBLE');
            if (i == 0) {
                active = row.locator;
                if (active != ref.previous) delta.active = 'REBIND';
            } else {
                push(backup,row.locator);
                if (row.locator != ref.previous) delta.backups_changed++;
            }
        }
        bindings[role] = {active, backups:backup};
        push(summary,delta);
    }
    return {report:{schema_version:1,status:'MATCH',reason:'EXACT',roles:summary}, bindings};
};
