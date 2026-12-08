'use strict';
import * as fs from 'fs';

// Offline PoC only. Input is a trusted synthetic local envelope, never a remote command.
function uuid(v) {
    return type(v) == 'string' && match(v, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/) != null;
}
function counter(v) {
    return type(v) == 'int' && v >= 0 && v <= 9007199254740991;
}
function hex(v, size) {
    return type(v) == 'string' && length(v) == size && match(v, /^[0-9a-f]+$/) != null;
}
function unknown() { return {status:'UNKNOWN'}; }
function digest(key) {
    // Only the two exact local identity namespaces are accepted. No user shell syntax.
    if (!match(key, /^signum-live-v1:[0-9a-f:-]+:(wan|main|torrent|dns)$/) &&
        !match(key, /^signum-ordered-v1:[0-9a-f]{32}:(wan|main|torrent|dns):(0|[1-9][0-9]{0,15})$/))
        return null;
    let proc = fs.popen("printf '%s' '" + key + "' | sha256sum", 'r');
    if (!proc) return null;
    let output = proc.read('all');
    if (proc.close() != 0 || type(output) != 'string') return null;
    let digest = substr(output, 0, 64);
    return hex(digest, 64) ? substr(digest, 0, 32) : null;
}
function sample(h, scope, name, uptime, profile) {
    let c = h.components?.[name];
    let s = c?.sample;
    if (s?.valid !== true || s.source != 'live_probe' ||
        s.boot_id != scope.boot_id || s.context != scope.context ||
        !counter(s.checked_uptime) || !counter(s.expires_uptime) ||
        s.checked_uptime < scope.started_uptime ||
        s.checked_uptime > scope.finished_uptime ||
        s.expires_uptime != s.checked_uptime + 120 ||
        s.id != scope.boot_id + ':' + scope.incarnation + ':' + scope.sequence + ':' + name)
        return unknown();
    if (uptime >= s.expires_uptime || uptime - s.checked_uptime >= 120)
        return {status:'STALE'};
    if (!(c.state in {OK:true,DOWN:true,DEGRADED:true,DISABLED:true})) return unknown();
    if (name == 'wan' && c.state == 'OK') {
        let direct = h.external_evidence?.direct_egress;
        if (direct?.state != 'OK' || direct.source != 'live_probe' ||
            type(direct.probe_attempts) != 'int' || direct.probe_attempts < 1)
            return unknown();
    }
    let key = profile == 'ordered-v1'
        ? 'signum-ordered-v1:' + replace(scope.boot_id,/-/g,'') + ':' + name + ':' + sprintf('%d',s.checked_uptime)
        : 'signum-live-v1:' + s.id;
    let id = digest(key);
    return id == null ? unknown() : {
        status:c.state, sample:{sample_id:id, age_seconds:uptime - s.checked_uptime}
    };
}
function project(frame) {
    if (!uuid(frame?.boot_id) || !counter(frame.uptime_seconds) ||
        !hex(frame?.gateway_id == null ? null : substr(frame.gateway_id,3),32) ||
        substr(frame.gateway_id,0,3) != 'gw_' ||
        !hex(frame.session_id,64) || !hex(frame.challenge,64) ||
        !counter(frame.sequence) || frame.sequence < 1 ||
        type(frame.gateway_version) != 'string' ||
        !match(frame.gateway_version,/^[0-9A-Za-z][0-9A-Za-z.+-]{0,31}$/))
        return null;
    let profile = frame.sample_profile ?? 'opaque-v1';
    if (profile != 'opaque-v1' && profile != 'ordered-v1') return null;
    let observations = {wan:unknown(),main:unknown(),torrent:unknown(),dns:unknown(),
        health_core:unknown(),lan_egress:unknown()};
    let h = frame.health;
    let e = h?.observation;
    if (h?.schema_version === 1 && e?.schema_version === 1 && e.valid === true &&
        e.boot_id == frame.boot_id && uuid(e.incarnation) &&
        counter(e.sequence) && e.sequence > 0 && e.sequence <= 999999999999 &&
        hex(e.context,64) && frame.previous_context == e.context &&
        counter(e.started_uptime) && counter(e.finished_uptime) &&
        e.started_uptime <= e.finished_uptime &&
        e.finished_uptime - e.started_uptime <= 35 &&
        e.finished_uptime <= frame.uptime_seconds) {
        for (let name in ['wan','main','torrent','dns'])
            observations[name] = sample(h,e,name,frame.uptime_seconds,profile);
    }
    return {schema_version:1,gateway_id:frame.gateway_id,
        boot_id:replace(frame.boot_id,/-/g,''),session_id:frame.session_id,
        challenge:frame.challenge,sequence:frame.sequence,
        gateway_version:frame.gateway_version,uptime_seconds:frame.uptime_seconds,
        observations:observations};
}
try {
    let raw = fs.stdin.read(32769);
    if (type(raw) != 'string' || length(raw) > 32768) exit(2);
    let result = project(json(raw));
    if (result == null) exit(2);
    print(sprintf('%J',result),'\n');
} catch (e) { exit(2); }
