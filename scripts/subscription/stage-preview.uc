'use strict';
// CP12 offline only. A preview is not an approval to apply or a network-health result.
import { read_fixture } from '../registry/wire.uc';
import { resolve } from '../registry/model.uc';

function shape(v, fields) {
    if (type(v) != 'object' || length(keys(v)) != length(fields)) return false;
    for (let k in fields) if (!(k in v)) return false;
    return true;
}
function counter(v) { return type(v) == 'int' && v >= 0 && v <= 2147483647; }
function alias(v, pattern) { return type(v) == 'string' && length(v) <= 32 && !!match(v, pattern); }

function result(reason, roles) {
    return {schema_version:1, status:roles == null ? 'REVIEW' : 'STAGE_PREVIEW',
            reason, roles:roles ?? [], apply_allowed:false};
}

function preview(f) {
    if (!shape(f, ['schema_version','mode','clock_epoch','now_tick','last_stage_sequence','request','registry']) ||
        f.schema_version !== 1 || f.mode !== 'synthetic' ||
        !alias(f.clock_epoch, /^lab_[a-z][a-z0-9_]*$/) || !counter(f.now_tick) ||
        !counter(f.last_stage_sequence) || type(f.registry) != 'object')
        return result('INVALID_REQUEST', null);
    let q = f.request, r = f.registry;
    if (!shape(q, ['operation','source','sequence','clock_epoch','issued_tick','baseline_generation','baseline_roles']) ||
        q.operation !== 'STAGE_ONLY' || !alias(q.source, /^src_[a-z][a-z0-9_]*$/) ||
        !alias(q.clock_epoch, /^lab_[a-z][a-z0-9_]*$/) || !counter(q.sequence) ||
        !counter(q.issued_tick) || !counter(q.baseline_generation) || type(q.baseline_roles) != 'array')
        return result('INVALID_REQUEST', null);
    if (q.clock_epoch !== f.clock_epoch || f.now_tick < q.issued_tick || f.now_tick - q.issued_tick >= 60)
        return result('STALE_REQUEST', null);
    if (q.sequence !== f.last_stage_sequence + 1)
        return result('SEQUENCE_CONFLICT', null);
    // Compare the entire reviewed baseline, not a caller-chosen hash or locator.
    // Conservative: changed formatting *inside* the parsed model (e.g. key order) can refuse.
    if (q.baseline_generation !== r.baseline_generation || sprintf('%J', q.baseline_roles) !== sprintf('%J', r.roles))
        return result('BASELINE_CHANGED', null);
    let match_result = resolve(r);
    if (match_result.report.status !== 'MATCH') return result(match_result.report.reason, null);
    // CP05 matched every old active/reserve. This single-source slice also requires
    // every staged row, including unused rows, to belong to the requested source.
    for (let row in r.staged)
        if (row.identity.source !== q.source) return result('SOURCE_MISMATCH', null);
    return result('ROLE_MATCH', match_result.report.roles);
}

let report = preview(length(ARGV) ? null : read_fixture());
print(sprintf('%J\n', report));
exit(report.status === 'STAGE_PREVIEW' ? 0 : 70);
