'use strict';
// Synthetic acceptance model only. One fixed capability, no installer or legacy readers.
const ID = ['boot','worker','context','sample_id','seq'];
const FACT = ['role','layer','path','family','source','capability','result','reason',
              ...ID,'start_uptime_s','end_uptime_s','expires_uptime_s','attempts'];
const SNAPSHOT = [...ID,'uptime_s'];
const FRAME = ['mode','now_uptime_s','before','after','previous','path_receipt','health'];

function report(reason, capability) {
    return {schema_version:1,scope:'SYNTHETIC_LAB',profile:'main-https-v4',
            capability:capability ?? 'UNKNOWN',reason,
            gateway_core:'UNKNOWN',client_acceptance:'UNKNOWN',policy_isolation:'UNKNOWN',
            delivery:'UNKNOWN',new_votes:0,actions_allowed:false};
}
function shape(v, fields) {
    if (type(v) != 'object' || length(keys(v)) != length(fields)) return false;
    for (let k in fields) if (!(k in v)) return false;
    return true;
}
function counter(v) { return type(v) == 'int' && v >= 0 && v <= 2147483647; }
function token(v) {
    return type(v) == 'string' && length(v) <= 48 && !!match(v, /^lab-[A-Za-z0-9_-]+$/);
}
function identity(v) {
    return token(v.boot) && token(v.worker) && token(v.context) && token(v.sample_id) &&
           counter(v.seq) && v.seq > 0;
}
function same_sample(a, b) {
    for (let k in ID) if (a[k] !== b[k]) return false;
    return true;
}
function comparable(previous, fact) {
    if (previous === null) return true; // Fresh isolated case, not an assertion of global novelty.
    return shape(previous,[...ID,'end_uptime_s']) && identity(previous) &&
        previous.context === fact.context && previous.worker === fact.worker && previous.boot === fact.boot &&
        previous.sample_id !== fact.sample_id && previous.seq + 1 === fact.seq &&
        counter(previous.end_uptime_s) && previous.end_uptime_s <= fact.start_uptime_s &&
        previous.end_uptime_s < fact.end_uptime_s;
}
export function project(frame) {
    if (!shape(frame, FRAME) || frame.mode !== 'synthetic' || !counter(frame.now_uptime_s) ||
        type(frame.health) != 'object') return report('FRAME_INVALID');
    let block = frame.health.role_evidence;
    if (!shape(block,['schema_version','facts']) || block.schema_version !== 1 || type(block.facts) != 'array')
        return report('BLOCK_UNSUPPORTED');
    // Do not pick a convenient positive from a partial/ambiguous larger collection.
    if (length(block.facts) != 1) return report('FACT_COUNT');
    let f = block.facts[0];
    if (!shape(f, FACT)) return report('FACT_SHAPE');
    if (!shape(frame.before,SNAPSHOT) || !shape(frame.after,SNAPSHOT) || !identity(f) ||
        !same_sample(f,frame.before) || !same_sample(f,frame.after)) return report('CONTEXT_MISMATCH');
    if (f.role !== 'main' || f.layer !== 'https' || f.capability !== 'https-response')
        return report('PROFILE_MISMATCH');
    if (f.path !== 'socks:main') return report('PATH_MISMATCH');
    if (f.family !== 'ipv4') return report('FAMILY_MISMATCH');
    if (f.source !== 'lab') return report('SOURCE_UNSUPPORTED');
    if (f.attempts !== 1) return report('NOT_SINGLE_ATTEMPT');
    if (!counter(f.start_uptime_s) || !counter(f.end_uptime_s) || !counter(f.expires_uptime_s) ||
        f.start_uptime_s > f.end_uptime_s || f.end_uptime_s > frame.now_uptime_s ||
        f.end_uptime_s - f.start_uptime_s > 35 || f.expires_uptime_s !== f.end_uptime_s + 120)
        return report('INVALID_TIME');
    if (frame.before.uptime_s !== f.start_uptime_s || frame.after.uptime_s !== f.end_uptime_s)
        return report('OBSERVATION_TIME_MISMATCH');
    if (frame.now_uptime_s >= f.expires_uptime_s) return report('EXPIRED');
    if (!comparable(frame.previous, f)) return report('HISTORY_UNCONFIRMED');
    // This is a separate **synthetic** input from the receiving side, joined to the exact observation.
    // The path string inside the candidate fact is not in itself a route confirmation.
    let p = frame.path_receipt;
    if (!shape(p,[...ID,'receiver','family','intended_hits','other_hits','start_uptime_s','end_uptime_s']) || !same_sample(f,p) ||
        p.start_uptime_s !== f.start_uptime_s || p.end_uptime_s !== f.end_uptime_s ||
        p.receiver !== 'main' || p.family !== 'ipv4' || p.intended_hits !== 1 || p.other_hits !== 0)
        return report('PATH_UNCONFIRMED');
    if (f.result === 'pass' && f.reason === 'response_valid') return report('RESPONSE_VALID','PASS');
    if (f.result === 'fail' && f.reason === 'response_timeout') return report('RESPONSE_TIMEOUT','FAIL');
    return report('RESULT_UNSUPPORTED');
};
