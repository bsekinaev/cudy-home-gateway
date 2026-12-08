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
// Local snapshot mode is for the isolated integration harness, not a service.
// No caller-controlled path in the JSON envelope; no raw snapshot on stdout.
function local_snapshot() {
    if (getenv('HG_SIGNUM_EXPORT') !== '1') return null;
    let runtime = getenv('HG_NOTIFICATION_RUNTIME_DIR') || '/tmp/home-gateway';
    let uid = fs.stat('/proc/self')?.uid;
    let parent = fs.lstat(runtime);
    let directory = fs.lstat(runtime + '/signum');
    let path = runtime + '/signum/health.json';
    let info = fs.lstat(path);
    if (type(uid) != 'int' || parent?.type != 'directory' || parent.uid != uid ||
        (parent.mode & 0022) != 0 || directory?.type != 'directory' || directory.uid != uid ||
        (directory.mode & 0777) != 0700 || info?.type != 'file' || info.uid != uid ||
        (info.mode & 0777) != 0600 || info.size < 1 || info.size > 8192)
        return null;
    let file = fs.open(path,'re');
    if (!file) return null;
    let raw;
    try { raw = file.read(8193); }
    catch (err) { file.close(); return null; }
    file.close();
    if (type(raw) != 'string' || length(raw) > 8192) return null;
    try { return json(raw); }
    catch (err) { return null; }
}

function local_frame(frame) {
    if (type(frame) != 'object') return null;
    let boot = trim(fs.readfile('/proc/sys/kernel/random/boot_id') ?? '');
    let uptime = split(trim(fs.readfile('/proc/uptime') ?? ''), ' ')[0];
    if (!uuid(boot) || !match(uptime,/^[0-9]+\.[0-9]+$/)) return null;
    frame.boot_id = boot;
    frame.uptime_seconds = int(uptime);
    frame.health = local_snapshot();
    return frame;
}

// AGT-002 first slice: interactive, bounded loopback-only integration process.
// Explicit lab opt-in, no installed service, no WAN exception, no arbitrary endpoint.
function lab_file(path, uid, limit) {
    let info = fs.lstat(path);
    if (info?.type != 'file' || info.uid != uid || (info.mode & 0777) != 0600 ||
        info.size < 1 || info.size > limit) return null;
    let file = fs.open(path,'re');
    if (!file) return null;
    let raw;
    try { raw = file.read(limit+1); }
    catch (err) { file.close(); return null; }
    file.close();
    return type(raw) == 'string' && length(raw) <= limit ? raw : null;
}

function lab_write(path, raw, uid) {
    let info = fs.lstat(path);
    if (info != null && (info.type != 'file' || info.uid != uid ||
        (info.mode & 0777) != 0600)) return false;
    let file = fs.open(path,'w',0600);
    if (!file) return false;
    let ok = file.write(raw) == length(raw);
    return file.close() != null && ok;
}

function lab_init() {
    if (getenv('HG_SIGNUM_LAB') !== '1' || getenv('HG_SIGNUM_EXPORT') !== '1') return null;
    let runtime = getenv('HG_NOTIFICATION_RUNTIME_DIR');
    if (type(runtime) != 'string' || !match(runtime,/^\/[A-Za-z0-9_./-]+$/) ||
        match(runtime,/(^|\/)\.\.?($|\/)/)) return null;
    let dir = runtime + '/signum-lab';
    let uid = fs.stat('/proc/self')?.uid;
    let parent = fs.lstat(runtime);
    let info = fs.lstat(dir);
    if (type(uid) != 'int' || parent?.type != 'directory' || parent.uid != uid ||
        (parent.mode & 0022) != 0 || info?.type != 'directory' || info.uid != uid ||
        (info.mode & 0777) != 0700) return null;
    let raw = lab_file(dir+'/agent.json',uid,4096);
    let ca = lab_file(dir+'/ca.pem',uid,8192);
    if (raw == null || ca == null) return null;
    let cfg = json(raw);
    if (type(cfg) != 'object' || length(keys(cfg)) != 3 ||
        type(cfg.gateway_id) != 'string' || !match(cfg.gateway_id,/^gw_[0-9a-f]{32}$/) ||
        type(cfg.token) != 'string' || !match(cfg.token,/^[A-Za-z0-9_-]{43}$/) ||
        type(cfg.port) != 'int' || cfg.port < 1024 || cfg.port > 65535) return null;
    return {dir,uid,cfg,session:null,sequence:1,boot:null,scope:null,session_until:0};
}

// v1 replies are flat objects of restricted ASCII strings and unsigned integers.
// Reject duplicates before json() can collapse them; no nested or escaped values.
function lab_decode(raw) {
    if (type(raw) != 'string' || length(raw) > 8192) return null;
    raw = trim(raw);
    if (substr(raw,0,1) != '{' || substr(raw,length(raw)-1) != '}') return null;
    let seen = {};
    let members = split(substr(raw,1,length(raw)-2),',');
    if (length(members) < 2 || length(members) > 4) return null;
    for (let member in members) {
        let m = match(member,/^[ \t\r\n]*"([a-z_]+)"[ \t\r\n]*:[ \t\r\n]*("[A-Za-z0-9_]+"|0|[1-9][0-9]{0,15})[ \t\r\n]*$/);
        if (m == null || m[1] in seen) return null;
        seen[m[1]] = true;
    }
    try { return json(raw); }
    catch (err) { return null; }
}

function lab_cleanup(agent) {
    for (let name in ['request.json','curl.conf']) {
        let path = agent.dir+'/'+name;
        let info = fs.lstat(path);
        if (info == null) continue;
        if (info.type != 'file' || info.uid != agent.uid ||
            (info.mode & 0777) != 0600 || !fs.unlink(path)) return false;
    }
    return true;
}

function lab_request(agent, operation, payload) {
    if (!(operation in {session:true,challenge:true,heartbeat:true}) ||
        type(payload) != 'string' || length(payload) > 8192) return null;
    let base = agent.dir;
    let body = base+'/request.json';
    let config = base+'/curl.conf';
    let options = 'url = "https://127.0.0.1:'+agent.cfg.port+'/api/v1/'+operation+'"\n' +
        'cacert = "'+base+'/ca.pem"\n' +
        'header = "Authorization: Bearer '+agent.cfg.token+'"\n' +
        'header = "Content-Type: application/json"\n' +
        'data-binary = "@'+body+'"\n';
    let output, code;
    try {
        if (lab_write(body,payload,agent.uid) && lab_write(config,options,agent.uid)) {
            // Path is allowlisted above. Credentials and payload never occur in argv.
            let proc = fs.popen("curl -q --config '"+config+
                "' --proto '=https' --noproxy '*' --connect-timeout 2 --max-time 5"+
                " --max-filesize 8192 --silent --write-out '\\n%{http_code}' 2>/dev/null",'r');
            if (proc) {
                try { output = proc.read(8197); }
                catch (err) {}
                code = proc.close();
            }
        }
    }
    catch (err) {}
    for (let path in [body,config]) {
        let info = fs.lstat(path);
        if (info?.type == 'file' && info.uid == agent.uid && (info.mode & 0777) == 0600)
            fs.unlink(path);
    }
    if (code != 0 || type(output) != 'string' || length(output) < 5 ||
        length(output) > 8196 || substr(output,length(output)-4,1) != '\n') return null;
    let status = substr(output,length(output)-3);
    if (!match(status,/^[0-9]{3}$/)) return null;
    let value = lab_decode(substr(output,0,length(output)-4));
    return value == null ? null : {status:int(status),body:value};
}

function lab_uptime() {
    let raw = split(trim(fs.readfile('/proc/uptime') ?? ''),' ')[0];
    return match(raw,/^[0-9]+\.[0-9]+$/) ? int(raw) : null;
}

function lab_response(result, size) {
    let value = result?.body;
    return result?.status === 200 && type(value) == 'object' &&
        length(keys(value)) == size && value.schema_version === 1;
}

function lab_reset(agent) {
    agent.session = null;
    agent.scope = null;
    agent.sequence = 1;
    agent.session_until = 0;
}

function lab_scope(frame) {
    let e = frame.health?.observation;
    if (frame.health?.schema_version !== 1 || e?.schema_version !== 1 || e.valid !== true ||
        e.boot_id !== frame.boot_id || !uuid(e.incarnation) || !hex(e.context,64) ||
        !counter(e.sequence) || e.sequence < 1 || e.sequence > 999999999999 ||
        !counter(e.started_uptime) || !counter(e.finished_uptime) ||
        e.started_uptime > e.finished_uptime || e.finished_uptime-e.started_uptime > 35 ||
        e.finished_uptime > frame.uptime_seconds || frame.uptime_seconds-e.finished_uptime >= 120)
        return null;
    return e.boot_id+':'+e.incarnation+':'+e.context;
}

function lab_tick(agent) {
    let frame = local_frame({gateway_id:agent.cfg.gateway_id,gateway_version:'1.0.0-rc.3',
        sample_profile:'ordered-v1'});
    if (frame == null) { lab_reset(agent); return {result:'UNAVAILABLE'}; }
    let boot = replace(frame.boot_id,/-/g,'');
    if (agent.boot !== boot || frame.uptime_seconds >= agent.session_until) lab_reset(agent);
    agent.boot = boot;
    if (agent.session == null) {
        let start = lab_uptime();
        let reply = lab_request(agent,'session',sprintf('%J',{
            schema_version:1,gateway_id:agent.cfg.gateway_id,boot_id:boot}));
        let v = reply?.body;
        if (start == null || !lab_response(reply,4) || !hex(v.session_id,64) ||
            v.next_sequence !== 1 || !counter(v.expires_in_ms) ||
            v.expires_in_ms <= 1000 || v.expires_in_ms > 86400000)
            return {result:'UNAVAILABLE'};
        agent.session = v.session_id;
        agent.session_until = start+int(v.expires_in_ms/1000)-1;
    }
    let start = lab_uptime();
    let reply = lab_request(agent,'challenge',sprintf('%J',{
        schema_version:1,gateway_id:agent.cfg.gateway_id,session_id:agent.session,
        sequence:agent.sequence}));
    let v = reply?.body;
    if (start == null || !lab_response(reply,4) || !hex(v.challenge,64) ||
        v.sequence !== agent.sequence || !counter(v.expires_in_ms) ||
        v.expires_in_ms <= 1000 || v.expires_in_ms > 10000) {
        lab_reset(agent); return {result:'UNAVAILABLE'};
    }
    let until = start+int(v.expires_in_ms/1000)-1;
    // Read the latest source once, after challenge. Retry uses identical serialized bytes.
    frame = local_frame(frame);
    let current = lab_uptime();
    if (frame == null || replace(frame.boot_id,/-/g,'') !== boot ||
        current == null || current >= until || current >= agent.session_until) { lab_reset(agent); return {result:'UNAVAILABLE'}; }
    let scope = lab_scope(frame);
    let fenced = scope == null || scope !== agent.scope;
    frame.previous_context = fenced ? null : frame.health.observation.context;
    frame.session_id = agent.session;
    frame.challenge = v.challenge;
    frame.sequence = agent.sequence;
    let heartbeat = project(frame);
    if (heartbeat == null) { lab_reset(agent); return {result:'UNAVAILABLE'}; }
    let payload = sprintf('%J',heartbeat);
    reply = lab_request(agent,'heartbeat',payload);
    let retried = false;
    let now = lab_uptime();
    if (reply == null && now != null && now+5 < until && now+5 < agent.session_until) {
        retried = true;
        reply = lab_request(agent,'heartbeat',payload);
    }
    v = reply?.body;
    if (!lab_response(reply,3) || v.sequence !== agent.sequence ||
        !(v.status in {ACCEPTED:true,DUPLICATE:true})) {
        lab_reset(agent); return {result:'UNAVAILABLE'};
    }
    // Only a valid ACK advances state or commits the context fence.
    agent.scope = scope;
    agent.sequence++;
    return {result:v.status,fence:fenced,retried};
}

function lab_main(autonomous) {
    let agent = lab_init();
    if (agent == null) return 2;
    let lockpath = agent.dir+'/agent.lock';
    let info = fs.lstat(lockpath);
    if (info != null && (info.type != 'file' || info.uid != agent.uid ||
        (info.mode & 0777) != 0600)) return 2;
    let lock = fs.open(lockpath,'a',0600);
    if (!lock) return 2;
    if (lock.lock('xn') == null) { lock.close(); return 2; }
    // Clean crash remnants only with exclusive ownership. A killed process tree
    // must be stopped before a replacement starts; this is not process fencing.
    if (!lab_cleanup(agent)) { lock.close(); return 2; }
    printf('%J\n',{result:'READY'}); fs.stdout.flush();
    if (autonomous) {
        // Two real 30-second-spaced cycles, bounded LAB run; no catch-up burst.
        // Production supervisor and indefinite service lifecycle remain separate.
        for (let i=0; i<2; i++) {
            let start = lab_uptime();
            let result;
            try { result = lab_tick(agent); }
            catch (err) { lab_reset(agent); result = {result:'UNAVAILABLE'}; }
            printf('%J\n',result); fs.stdout.flush();
            if (i == 1) break;
            let now = lab_uptime();
            if (start == null || now == null || now < start) { lock.close(); return 2; }
            let delay = 30-(now-start);
            // Seconds are floored; add one second to avoid a sub-30s interval.
            if (delay >= 0 && system('sleep '+sprintf('%d',delay+1)) != 0) {
                lock.close(); return 2;
            }
        }
        let clean = lab_cleanup(agent);
        lock.close();
        return clean ? 0 : 2;
    }
    // Fixed five-byte commands, at most 32 cycles in the CI-only process.
    for (let i=0; i<32; i++) {
        let command = fs.stdin.read(5);
        if (command == null || command == 'stop\n') { lock.close(); return 0; }
        if (command != 'tick\n') { lock.close(); return 2; }
        let result;
        try { result = lab_tick(agent); }
        catch (err) { lab_reset(agent); result = {result:'UNAVAILABLE'}; }
        printf('%J\n',result); fs.stdout.flush();
    }
    lock.close();
    return 0;
}

if (length(ARGV) == 1 && ARGV[0] == 'agent-lab') exit(lab_main(false));
if (length(ARGV) == 1 && ARGV[0] == 'agent-auto-lab') exit(lab_main(true));
try {
    let raw = fs.stdin.read(32769);
    if (type(raw) != 'string' || length(raw) > 32768) exit(2);
    let frame = json(raw);
    if (length(ARGV) == 1 && ARGV[0] == 'snapshot') frame = local_frame(frame);
    else if (length(ARGV) != 0) exit(2);
    let result = frame == null ? null : project(frame);
    if (result == null) exit(2);
    print(sprintf('%J',result),'\n');
} catch (e) { exit(2); }
