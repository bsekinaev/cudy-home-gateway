#!/usr/bin/env ucode
'use strict';

import * as fs from 'fs';

const GATEWAY = ARGV[0] || '/usr/bin/gateway';
const MODE = ARGV[1] || 'show';

const RUNTIME_DIR = getenv('HG_NOTIFICATION_RUNTIME_DIR') || '/tmp/home-gateway';
const RUNTIME_FILE = RUNTIME_DIR + '/incidents.runtime.json';
const LOCK_FILE = RUNTIME_DIR + '/incidents.lock';

const STATE_DIR = getenv('HG_NOTIFICATION_STATE_DIR') || '/etc/home-gateway/state';
const JOURNAL_FILE = STATE_DIR + '/incidents.jsonl';
// Match the existing delivery reader's MAX_BYTES, including delimiters.
const JOURNAL_MAX_BYTES = 2097152;

const OPEN_THRESHOLD = 3;
const CHANGE_THRESHOLD = 3;
const RECOVERY_THRESHOLD = 2;

const COMPONENTS = [
    { name: 'wan', role: 'core', label: 'WAN' },
    { name: 'dns', role: 'core', label: 'DNS' },
    { name: 'main', role: 'core', label: 'MAIN' },
    { name: 'torrent', role: 'service', label: 'Torrent' },
    { name: 'redmi', role: 'policy', label: 'Redmi' },
    { name: 'asata', role: 'policy', label: 'ASATA' },
    { name: 'tailscale', role: 'service', label: 'Tailscale' }
];

function shellquote(value) {
    return `'${replace(`${value}`, "'", "'\\''")}'`;
}

function run_command(command) {
    let proc = fs.popen(command, 'r');

    if (!proc)
        return { code: 127, output: '' };

    let output = proc.read('all');
    let code = proc.close();

    return {
        code,
        output: output ?? ''
    };
}

function run_gateway(args) {
    let command = `/bin/sh ${shellquote(GATEWAY)}`;

    for (let arg in args)
        command += ` ${shellquote(arg)}`;

    return run_command(command);
}

function ensure_runtime_dir() {
    if (fs.stat(RUNTIME_DIR) == null)
        fs.mkdir(RUNTIME_DIR);
}

function ensure_state_dir() {
    if (fs.stat('/etc/home-gateway') == null)
        fs.mkdir('/etc/home-gateway');

    if (fs.stat(STATE_DIR) == null)
        fs.mkdir(STATE_DIR);
}

function read_json_file(path, fallback) {
    let raw = fs.readfile(path);

    if (raw == null || !length(trim(raw)))
        return fallback;

    try {
        let value = json(raw);

        if (type(value) == 'object')
            return value;
    }
    catch (e) {
        warn(`incidents: invalid JSON in ${path}\n`);
    }

    return fallback;
}

function atomic_write_json(path, value) {
    if (fs.stat(path)?.type == 'directory') {
        warn('incidents: target is a directory\n');
        return false;
    }
    let tmp = `${path}.tmp.${time()}`;
    let file = fs.open(tmp, 'w');

    if (!file) {
        warn(`incidents: unable to open ${tmp}\n`);
        return false;
    }

    if (file.write(value) == null || file.write('\n') == null) {
        file.close();
        run_command(`/bin/rm -f ${shellquote(tmp)}`);
        warn(`incidents: unable to write ${tmp}\n`);
        return false;
    }

    file.close();

    let result = run_command(`/bin/mv -f ${shellquote(tmp)} ${shellquote(path)}`);

    if (result.code != 0) {
        run_command(`/bin/rm -f ${shellquote(tmp)}`);
        warn(`incidents: unable to replace ${path}\n`);
        return false;
    }

    return true;
}

function acquire_tick_lock() {
    ensure_runtime_dir();

    // CLOEXEC обязателен: gateway health запускается как child process.
    let file = fs.open(LOCK_FILE, 'ae');

    if (!file) {
        warn('incidents: unable to open lock file\n');
        return null;
    }

    if (file.lock('xn') == null) {
        warn('incidents: another tick is already running\n');
        file.close();
        return null;
    }

    return file;
}

function empty_runtime() {
    return {
        schema_version: 1,
        updated_at: null,
        candidates: {}
    };
}

function load_runtime() {
    let runtime = read_json_file(RUNTIME_FILE, empty_runtime());

    if (runtime?.schema_version != 1 || type(runtime?.candidates) != 'object')
        return empty_runtime();

    return runtime;
}

function candidate(runtime, component) {
    let current = runtime?.candidates?.[component];

    if (type(current) != 'object') {
        current = {
            state: 'UNKNOWN',
            count: 0,
            reason: 'unknown',
            first_seen: null,
            last_seen: null
        };

        runtime.candidates[component] = current;
    }

    return current;
}

function set_candidate(runtime, component, state, count, reason, first_seen, last_seen) {
    runtime.candidates[component] = {
        state,
        count,
        reason,
        first_seen,
        last_seen,
        first_uptime: count > 0 ? runtime.observation?.finished_uptime : null,
        boot_id: runtime.observation?.boot_id
    };

    return runtime.candidates[component];
}

function advance_candidate(runtime, component, state, reason, now) {
    let current = candidate(runtime, component);

    if (current.state == state) {
        let count = int(current.count ?? 0);

        if (count < 0)
            count = 0;

        current.count = count + 1;
        current.reason = reason;
        current.last_seen = now;

        if (current.first_seen == null)
            current.first_seen = now;

        return current;
    }

    return set_candidate(runtime, component, state, 1, reason, now, now);
}

function reset_candidate(runtime, component, state, reason, now) {
    return set_candidate(runtime, component, state, 0, reason, null, now);
}

function load_active_incidents() {
    let active = {};
    // A terminal receipt fences this ID while RECOVERED remains in the retained
    // journal. No new persistent index or unbounded historical tombstone store.
    let closed = {};
    let raw = fs.readfile(JOURNAL_FILE);

    if (raw == null || !length(raw))
        return active;

    for (let line in split(raw, '\n')) {
        line = trim(line);

        if (!length(line))
            continue;

        let event;

        try {
            event = json(line);
        }
        catch (e) {
            // Возможный неполный хвост после power loss игнорируется.
            continue;
        }

        if (type(event) != 'object' || event?.schema_version != 1)
            continue;

        let component = event?.component;
        let kind = event?.event;
        let incident_id = event?.incident_id;

        if (component == null || incident_id == null)
            continue;

        let role_id = type(component) == 'string' && type(incident_id) == 'string' &&
            index(incident_id, component + '-') == 0 &&
            match(incident_id, /^(wan|dns|main|torrent|redmi|asata|tailscale)-[0-9]+$/) != null;

        if (kind == 'OPEN') {
            if (role_id && closed[incident_id])
                continue;
            active[component] = {
                incident_id,
                component,
                role: event?.role ?? 'unknown',
                state: event?.state ?? 'UNKNOWN',
                reason: event?.reason ?? 'unknown',
                opened_at: event?.opened_at ?? event?.at ?? null,
                changed_at: event?.at ?? null,
                opened_boot_id: event?.opened_boot_id,
                opened_uptime: event?.opened_uptime,
                opened_context: event?.opened_context
            };
        }
        else if (kind == 'STATE_CHANGED') {
            let current = active[component];

            if (type(current) == 'object' && current.incident_id == incident_id) {
                current.state = event?.state ?? current.state;
                current.reason = event?.reason ?? current.reason;
                current.changed_at = event?.at ?? current.changed_at;
            }
        }
        else if (kind == 'RECOVERED') {
            // Compaction can retain a terminal event even when its OPEN is no
            // longer present; a subsequent replay of that ID is still stale.
            if (role_id && type(event.at) == 'int' && event.at >= 0)
                closed[incident_id] = true;
            let current = active[component];

            if (type(current) == 'object' && current.incident_id == incident_id)
                delete active[component];
        }
    }

    return active;
}

let journal_tail_repaired = false;
function repair_journal_tail() {
    let before=fs.lstat(JOURNAL_FILE);
    if(before==null) return true;
    if(before.type!='file' || before.nlink!=1 || before.size>JOURNAL_MAX_BYTES) return false;
    let raw=fs.readfile(JOURNAL_FILE);
    if(raw==null) return false;
    if(!length(raw) || substr(raw,-1)=='\n') return true;
    let edge=rindex(raw,'\n'), prefix=edge>=0?substr(raw,0,edge+1):'';
    let tail=substr(raw,edge+1);
    try {
        let event=json(tail);
        // A complete event can lose only its final delimiter during power loss.
        // Preserve it. Structurally invalid complete JSON is not a partial tail.
        if(type(event)!='object' || event.schema_version!=1 ||
            index(['OPEN','STATE_CHANGED','RECOVERED'],event.event)<0 ||
            type(event.incident_id)!='string' || type(event.at)!='int') return false;
        prefix+=tail+'\n';
    }
    catch(error) { /* Only the unfinished last record is discarded. */ }
    if(length(prefix)>JOURNAL_MAX_BYTES) return false;
    let temporary=JOURNAL_FILE+'.tail-repair.'+time();
    let file=fs.open(temporary,'wxe',0600);
    if(!file) return false;
    let ok=file.write(prefix)==length(prefix) && file.flush()!=null;
    let closed=file.close();
    if(!ok || closed==null || run_command('/bin/busybox fsync '+shellquote(temporary)).code!=0) {
        fs.unlink(temporary); return false;
    }
    let current=fs.lstat(JOURNAL_FILE);
    if(current?.inode!=before.inode || current.size!=before.size || current.mtime!=before.mtime ||
        !fs.rename(temporary,JOURNAL_FILE)) { fs.unlink(temporary); return false; }
    if(run_command('/bin/busybox fsync '+shellquote(STATE_DIR)).code!=0) return false;
    journal_tail_repaired=true;
    return true;
}

function append_events(events) {
    if (!length(events))
        return true;

    // The incident and delivery paths share a bounded journal. Refuse the
    // entire projected batch before opening it for append; otherwise even one
    // successful transition could grow the file beyond the delivery/compaction
    // reader's limit and make its existing pending work inaccessible.
    let raw = '';
    for (let event in events)
        raw += sprintf('%J\n', event);
    let current = fs.lstat(JOURNAL_FILE);
    if ((current != null && (current.type != 'file' || current.nlink != 1)) ||
        (current?.size ?? 0) + length(raw) > JOURNAL_MAX_BYTES) {
        warn('incidents: journal append capacity or file check failed\n');
        return false;
    }

    ensure_state_dir();

    let file = fs.open(JOURNAL_FILE, 'a');
    if (!file) {
        warn('incidents: unable to open journal\n');
        return false;
    }
    let ok = file.write(raw) == length(raw) && file.flush() != null;
    let closed = file.close();
    if (!ok || closed == null) {
        warn('incidents: unable to append journal\n');
        return false;
    }
    return true;
}

// Compact chat code only; persistent IDs retain the complete legacy-compatible
// decimal encoding. No identifier is shortened in the journal or delivery dedup.
function incident_chat_code(id) {
    let m=match(id,/^(wan|dns|main|torrent|redmi|asata|tailscale)-8([0-9]{64})([0-9]{64})([0-9]{20})$/);
    if(m==null) return id;
    let pairs=['00','01','02','03','04','05','06','07','08','09','10','11','12','13','14','15'];
    let parts=[];
    for(let value in [m[2],m[3]]) {
        let hex='';
        for(let i=0;i<8;i++) {
            let n=index(pairs,substr(value,i*2,2));
            if(n<0) return id;
            hex+=substr('0123456789abcdef',n,1);
        }
        push(parts,hex);
    }
    return `${m[1]}-${parts[0]}-${parts[1]}-${replace(m[4],/^0+/,'') || '0'}`;
}

function new_event(kind, component, role, incident_id, state, reason, now) {
    return {
        schema_version: 1,
        event: kind,
        incident_id,
        component,
        role,
        state,
        reason,
        at: now
    };
}

function process_component(spec, observation, now, runtime, active, events) {
    let name = spec.name;
    let role = observation?.role ?? spec.role;
    let state = `${observation?.state ?? 'UNKNOWN'}`;
    let reason = `${observation?.reason ?? 'unknown'}`;
    let incident = active[name];
    if (type(runtime.context_boundaries) != 'object') runtime.context_boundaries = {};
    if (incident?.opened_context != null && runtime.observation?.context != null &&
        incident.opened_context != runtime.observation.context)
        runtime.context_boundaries[incident.incident_id] = true;

    if (state != 'OK' &&
        state != 'DEGRADED' &&
        state != 'DOWN' &&
        state != 'UNKNOWN' &&
        state != 'MAINTENANCE')
        state = 'UNKNOWN';

    // UNKNOWN и MAINTENANCE не открывают и не закрывают incident.
    // Они только прерывают текущий debounce candidate.
    if (state == 'UNKNOWN' || state == 'MAINTENANCE') {
        reset_candidate(runtime, name, state, reason, now);
        return;
    }

    if (type(incident) != 'object') {
        if (state == 'OK') {
            reset_candidate(runtime, name, state, reason, now);
            return;
        }

        let c = advance_candidate(runtime, name, state, reason, now);

        if (c.count < OPEN_THRESHOLD)
            return;

        let opened_at = c.first_seen ?? now;
        let e = runtime.observation;
        let incident_id = `${name}-${opened_at}`;
        if (e?.boot_id != null && e?.incarnation != null) {
            let boot = replace(e.boot_id, /-/g, '');
            let incarnation = replace(e.incarnation, /-/g, '');
            if(match(boot,/^[a-f0-9]{32}$/)==null || match(incarnation,/^[a-f0-9]{32}$/)==null ||
                type(e.sequence)!='int' || e.sequence<0) {
                reset_candidate(runtime,name,'UNKNOWN','invalid_sample_identity',now); return;
            }
            // Fixed-width decimal encoding preserves all UUID bits while keeping
            // the installed baseline's component-[0-9]+ journal/queue grammar.
            let digits='8';
            for(let value in [boot,incarnation]) for(let i=0;i<32;i++)
                digits+=sprintf('%02d',index('0123456789abcdef',substr(value,i,1)));
            incident_id = `${name}-${digits}${sprintf('%020d',e.sequence)}`;
        }
        let event = new_event('OPEN', name, role, incident_id, state, reason, now);

        event.opened_at = opened_at;
        event.opened_boot_id = c.boot_id;
        event.opened_uptime = c.first_uptime;
        event.opened_context = runtime.observation?.context;

        active[name] = {
            incident_id,
            component: name,
            role,
            state,
            reason,
            opened_at,
            changed_at: now,
            opened_boot_id: event.opened_boot_id,
            opened_uptime: event.opened_uptime,
            opened_context: event.opened_context
        };

        push(events, event);
        reset_candidate(runtime, name, state, reason, now);
        return;
    }

    if (state == incident.state) {
        reset_candidate(runtime, name, state, reason, now);
        return;
    }

    if (state == 'OK') {
        let c = advance_candidate(runtime, name, state, reason, now);

        if (c.count < RECOVERY_THRESHOLD)
            return;

        let event = new_event(
            'RECOVERED',
            name,
            incident.role ?? role,
            incident.incident_id,
            'OK',
            reason,
            now
        );

        event.previous_state = incident.state;
        event.previous_reason = incident.reason;
        event.opened_at = incident.opened_at;

        let opened_at = int(incident.opened_at ?? now);
        event.duration_seconds = now >= opened_at ? now - opened_at : null;
        event.duration_scope = 'same_boot_observation_lifecycle';
        event.observed_duration_seconds = incident.opened_boot_id == runtime.observation?.boot_id &&
            incident.opened_uptime != null && runtime.observation?.finished_uptime >= incident.opened_uptime ?
            runtime.observation.finished_uptime - incident.opened_uptime : null;
        event.context_changed = runtime.context_boundaries[incident.incident_id] == true;
        delete runtime.context_boundaries[incident.incident_id];

        push(events, event);
        delete active[name];
        reset_candidate(runtime, name, state, reason, now);
        return;
    }

    // DEGRADED <-> DOWN также требуют устойчивого подтверждения.
    let c = advance_candidate(runtime, name, state, reason, now);

    if (c.count < CHANGE_THRESHOLD)
        return;

    let event = new_event(
        'STATE_CHANGED',
        name,
        incident.role ?? role,
        incident.incident_id,
        state,
        reason,
        now
    );

    event.previous_state = incident.state;
    event.previous_reason = incident.reason;
    event.opened_at = incident.opened_at;

    push(events, event);

    incident.state = state;
    incident.reason = reason;
    incident.changed_at = now;

    reset_candidate(runtime, name, state, reason, now);
}

function fetch_health() {
    let result = run_gateway([ 'health', '--json' ]);

    // gateway health intentionally returns 1 when the observed system is unhealthy.
    if (result.code != 0 && result.code != 1) {
        warn(`incidents: gateway health failed, exit=${result.code}\n`);
        return null;
    }

    try {
        let health = json(result.output);

        if (type(health) == 'object' &&
            health?.schema_version == 1 &&
            type(health?.components) == 'object')
            return health;
    }
    catch (e) {
        warn('incidents: gateway health returned invalid JSON\n');
    }

    return null;
}

function active_count(active) {
    let count = 0;

    for (let spec in COMPONENTS) {
        if (type(active[spec.name]) == 'object')
            count++;
    }

    return count;
}


const HISTORY_RAM = RUNTIME_DIR + '/monitor-history.json';
const HISTORY_DISK = STATE_DIR + '/monitor-history.json';
const HISTORY_CAP = 2097152;
function empty_history() {
    return { schema_version: 1, records: [], daily: [], events: [], truncated: false, last: null, flushed_uptime: null };
}
function load_history() {
    let h = read_json_file(HISTORY_RAM, null);
    let ram_unreadable = fs.stat(HISTORY_RAM) != null &&
        (h?.schema_version != 1 || type(h?.records) != 'array' || type(h?.daily) != 'array');
    if (h?.schema_version != 1 || type(h?.records) != 'array' || type(h?.daily) != 'array')
        h = read_json_file(HISTORY_DISK, null);
    let disk_unreadable = h == null && fs.stat(HISTORY_DISK) != null;
    if (h?.schema_version != 1 || type(h?.records) != 'array' || type(h?.daily) != 'array') {
        disk_unreadable = disk_unreadable || h != null;
        h = empty_history();
    }
    if (ram_unreadable || disk_unreadable) {
        h.truncated = true;
        h.recovery = ram_unreadable ? 'runtime_checkpoint_unreadable' : 'persistent_checkpoint_unreadable';
    }
    if (h.last != null && (type(h.last) != 'object' || type(h.last.uptime) != 'int' ||
        type(h.last.boot_id) != 'string' || type(h.last.components) != 'object')) {
        h.last = null; h.truncated = true;
    }
    if (h.events == null) h.events = [];
    let good_events = [];
    if (type(h.events) == 'array') for (let event in h.events) {
        if (type(event) == 'object' && type(event.incident_id) == 'string' &&
            type(event.at) == 'int' && index(['OPEN','STATE_CHANGED','RECOVERED'],event.event)>=0 &&
            length(filter(COMPONENTS, spec=>spec.name==event.component))==1)
            push(good_events,event);
        else h.truncated=true;
    }
    else h.truncated=true;
    h.events=good_events;
    let rows = [];
    for (let r in h.records) {
        if (type(r) != 'object' || type(r.boot_id) != 'string' || type(r.end_uptime) != 'int' ||
            (!r.gap && (type(r.seconds) != 'int' || r.seconds <= 0 || type(r.components) != 'object'))) {
            h.truncated = true; continue;
        }
        let valid = true;
        if (!r.gap) for (let spec in COMPONENTS) {
            let c = r.components[spec.name];
            if (type(c) != 'object' || type(c.covered_seconds) != 'int' ||
                c.covered_seconds < 0 || c.covered_seconds > r.seconds) valid = false;
        }
        if (valid) push(rows, r); else h.truncated = true;
    }
    h.records = rows;
    rows = [];
    for (let d in h.daily) {
        if (type(d) == 'object' && type(d.day) == 'int' && type(d.components) == 'object') push(rows, d);
        else h.truncated = true;
    }
    h.daily = rows;
    return h;
}
function valid_sample(c, e) {
    let s = c?.sample;
    // Older v1 test/consumer envelopes may omit valid; an explicit false
    // must never admit a contradictory individually valid sample.
    return e?.schema_version == 1 && e?.valid !== false && type(e?.boot_id) == 'string' &&
        type(e?.context) == 'string' && type(e?.finished_uptime) == 'int' &&
        s?.valid == true && type(s?.id) == 'string' && length(s.id) > 0 &&
        s?.boot_id == e.boot_id && s?.context == e.context &&
        type(s?.checked_uptime) == 'int' && type(s?.expires_uptime) == 'int' &&
        s.checked_uptime <= e.finished_uptime && e.finished_uptime <= s.expires_uptime;
}
function recovery_decision(health) {
    let wan = health?.external_evidence?.direct_egress;
    let main = health?.external_evidence?.main_egress;
    let state = health?.components?.main?.state;
    if (health?.observation?.valid != true)
        return 'INSUFFICIENT_EVIDENCE';
    if (health?.components?.wan?.state != 'OK' || wan?.state != 'OK')
        return 'WAIT_FOR_WAN';
    if (state == 'OK' && main?.state == 'OK')
        return 'KEEP_MAIN';
    if (wan?.freshness == 'live' && main?.freshness == 'live' &&
        main?.state != 'OK' && main?.secondary_attempted == true &&
        (state == 'DOWN' || state == 'DEGRADED'))
        return 'REVIEW_CANDIDATES';
    return 'INSUFFICIENT_EVIDENCE';
}

function record_recovery_review(health, runtime, now) {
    let scope = health.observation;
    let rows = type(runtime.recovery_reviews) == 'array' ? runtime.recovery_reviews : [];
    let wan = health.components.wan;
    let main = health.components.main;
    if (scope?.valid != true || !valid_sample(wan, scope) || !valid_sample(main, scope))
        return;
    let previous = rows[length(rows) - 1];
    if (previous?.boot_id == scope.boot_id && previous?.context == scope.context &&
        (previous.main_checked >= main.sample.checked_uptime ||
         previous.wan_checked >= wan.sample.checked_uptime))
        return;
    push(rows, {
        at: now, boot_id: scope.boot_id, context: scope.context,
        main_checked: main.sample.checked_uptime, wan_checked: wan.sample.checked_uptime,
        decision: recovery_decision(health), changes_applied: false
    });
    runtime.recovery_reviews = slice(rows, max(0, length(rows) - 16));
}

function gated_component(spec, health, runtime) {
    let c = health.components?.[spec.name] ?? {};
    if (getenv('HG_INCIDENTS_LEGACY_SAMPLES') == '1' && health?.observation == null) return c;
    if (!valid_sample(c, health?.observation)) return { state: 'UNKNOWN', reason: 'invalid_or_stale_sample' };
    if (type(runtime.samples) != 'object') runtime.samples = {};
    let p = runtime.samples[spec.name];
    let a = c.sample;
    if (p?.id == a.id || (p?.boot_id == a.boot_id && p?.context == a.context && p?.checked_uptime >= a.checked_uptime))
        return null;
    runtime.samples[spec.name] = { id: a.id, boot_id: a.boot_id, context: a.context, checked_uptime: a.checked_uptime };
    return c;
}
function record_history(health, epoch, events) {
    let e = health?.observation;
    if (e?.schema_version != 1 || type(e?.finished_uptime) != 'int') return true;
    let h = load_history();
    if(journal_tail_repaired) { h.truncated=true; h.journal_tail_repaired=true; }
    let p = h.last;
    let c = { boot_id: e.boot_id, context: e.context, incarnation:e.incarnation, sequence:e.sequence, uptime: e.finished_uptime,
        epoch: epoch >= 1700000000 ? epoch : null, trusted: e.wall_time_trusted == true, components: {} };
    if(p?.boot_id==c.boot_id && p?.incarnation==c.incarnation && p?.sequence==c.sequence &&
        p?.uptime==c.uptime) return true;
    for (let spec in COMPONENTS) {
        let a = health.components?.[spec.name];
        c.components[spec.name] = valid_sample(a, e) ? { state: a.state, expires: a.sample.expires_uptime } :
            { state: 'UNKNOWN', expires: c.uptime };
    }
    if (p?.boot_id == c.boot_id && p?.context == c.context && p?.incarnation==c.incarnation &&
        p?.sequence+1==c.sequence && !e.gap_before && type(p?.uptime) == 'int' && c.uptime > p.uptime) {
        let duration = c.uptime - p.uptime;
        let r = { boot_id: c.boot_id, end_uptime: c.uptime, start_epoch: p.epoch, end_epoch: c.epoch,
            seconds: duration, components: {} };
        if (p.epoch == null || c.epoch == null || c.epoch-p.epoch-duration > 5 || c.epoch-p.epoch-duration < -5) {
            r.start_epoch = null; r.end_epoch = null;
        }
        for (let spec in COMPONENTS) {
            let a = p.components?.[spec.name];
            let covered = (a?.state == 'OK' || a?.state == 'DOWN' || a?.state == 'DEGRADED') ? max(0, min(c.uptime, a?.expires ?? p.uptime) - p.uptime) : 0;
            r.components[spec.name] = { state: a?.state ?? 'UNKNOWN', covered_seconds: covered, unknown_seconds: duration-covered };
        }
        // Run-length encode stable complete intervals; transitions and partial expiry remain separate.
        let tail = length(h.records) ? h.records[length(h.records)-1] : null;
        let merge = tail != null && !tail.gap && tail.boot_id == r.boot_id &&
            tail.end_uptime == p.uptime && tail.end_epoch == r.start_epoch;
        for (let spec in COMPONENTS) {
            let a = tail?.components?.[spec.name]; let b = r.components[spec.name];
            if (a?.state != b.state ||
                !((a?.covered_seconds == 0 && b.covered_seconds == 0) ||
                  (a?.covered_seconds == tail?.seconds && b.covered_seconds == r.seconds))) merge = false;
        }
        if (merge) {
            tail.end_uptime = r.end_uptime; tail.end_epoch = r.end_epoch; tail.seconds += r.seconds;
            for (let spec in COMPONENTS) {
                tail.components[spec.name].covered_seconds += r.components[spec.name].covered_seconds;
                tail.components[spec.name].unknown_seconds += r.components[spec.name].unknown_seconds;
            }
        }
        else push(h.records, r);
        if (p.epoch != null && c.epoch != null && (c.epoch-p.epoch-duration <= 5 && c.epoch-p.epoch-duration >= -5)) {
            // Split by UTC midnight; only the retained 30 days are materialized.
            let cursor = max(p.epoch, (int(c.epoch/86400)-29)*86400);
            while (cursor < c.epoch) {
                let day = int(cursor / 86400);
                let end = min(c.epoch, (day+1)*86400);
                let bucket = null;
                for (let d in h.daily) if (d.day == day) bucket = d;
                if (bucket == null) { bucket = { day, components: {} }; push(h.daily, bucket); }
                for (let spec in COMPONENTS) {
                    if (bucket.components[spec.name] == null)
                        bucket.components[spec.name] = { covered_seconds: 0, unknown_seconds: 0, ok_seconds: 0 };
                    let t = bucket.components[spec.name]; let a = r.components[spec.name];
                    let covered = max(0, min(end, p.epoch+a.covered_seconds)-cursor);
                    t.covered_seconds += covered; t.unknown_seconds += end-cursor-covered;
                    if (a.state == 'OK') t.ok_seconds += covered;
                }
                cursor = end;
            }
        }
    }
    else if (p != null && (p.boot_id != c.boot_id || p.context != c.context ||
        p.incarnation!=c.incarnation || p.sequence+1!=c.sequence || e.gap_before))
        push(h.records, { gap: true, gap_reason:p.boot_id!=c.boot_id?'boot':
            p.context!=c.context?'context':p.incarnation!=c.incarnation?'worker':'missing_observation',
            boot_id: c.boot_id, end_epoch: c.epoch, end_uptime: c.uptime });
    for (let event in events ?? []) push(h.events, {
        event:event.event, component:event.component, incident_id:event.incident_id,
        at:event.at, observed_boot_id:event.observed_boot_id, observed_uptime:event.observed_uptime,
        state:event.state, observed_duration_seconds:event.observed_duration_seconds ?? null,
        context_changed:event.context_changed==true, wall_time_trusted:event.wall_time_trusted==true
    });
    let recent_events=[];
    for (let event in h.events) {
        let age=event.observed_boot_id==c.boot_id && type(event.observed_uptime)=='int'
            ? c.uptime-event.observed_uptime : c.epoch!=null ? c.epoch-event.at : null;
        if (age!=null && age>=0 && age<=604800) push(recent_events,event);
    }
    h.events=recent_events;
    while (length(h.events)>512) { shift(h.events); h.truncated=true; }
    h.last = c;
    let keep = [];
    for (let r in h.records) {
        // Use the same time domain for admission and clipping. A correction
        // of the wall clock must not discard (or prolong) same-boot detail.
        let age = r.boot_id == c.boot_id ? c.uptime-r.end_uptime :
            c.epoch != null && r.end_epoch != null ? c.epoch-r.end_epoch : null;
        // An interval ending at the left boundary contributes no detail;
        // retaining it and clipping to zero previously marked normal expiry
        // as corrupt/truncated on the next read.
        if (age != null && age < 604800) {
            if (!r.gap && age >= 0) {
                let remove = max(0, r.seconds-(604800-age));
                if (remove > 0) {
                    r.seconds -= remove;
                    if (r.start_epoch != null) r.start_epoch += remove;
                    for (let spec in COMPONENTS) {
                        let a = r.components[spec.name];
                        a.covered_seconds = max(0, a.covered_seconds-remove);
                        a.unknown_seconds = r.seconds-a.covered_seconds;
                    }
                }
            }
            push(keep, r);
        }
    }
    h.records = keep; keep = [];
    for (let d in h.daily) if (c.epoch == null || d.day >= int(c.epoch/86400)-29) push(keep, d);
    h.daily = keep;
    while (length(sprintf('%J', h.daily)) > 524288 && length(h.daily)) { shift(h.daily); h.truncated = true; }
    while (length(sprintf('%J', h)) > HISTORY_CAP && length(h.records)) { shift(h.records); h.truncated = true; }
    while (length(sprintf('%J', h)) > HISTORY_CAP && length(h.events)) { shift(h.events); h.truncated = true; }
    if (p?.boot_id != c.boot_id || h.flushed_uptime == null || c.uptime-h.flushed_uptime >= 900) {
        ensure_state_dir(); h.flushed_uptime = c.uptime;
        if (!atomic_write_json(HISTORY_DISK, h)) {
            h.flushed_uptime = null; h.truncated = true; atomic_write_json(HISTORY_RAM, h); return false;
        }
    }
    return atomic_write_json(HISTORY_RAM, h);
}
function history_query_clock() {
    // Local CLI fixture seam only; these values are never persisted as observations.
    let boot = getenv('HG_HISTORY_QUERY_BOOT_ID') ?? trim(fs.readfile('/proc/sys/kernel/random/boot_id') ?? '');
    let raw = split(trim(fs.readfile('/proc/uptime') ?? ''), ' ')[0];
    let uptime = int(getenv('HG_HISTORY_QUERY_UPTIME') ?? raw);
    let epoch = int(getenv('HG_HISTORY_QUERY_EPOCH') ?? time());
    return { boot_id: boot, uptime, epoch };
}
function history_summary(human) {
    let period = ARGV[2] || 'day';
    if (period != 'day' && period != 'week') return 2;
    let h = load_history(); let span = period == 'week' ? 604800 : 86400;
    let clock = history_query_clock();
    let age = null;
    if (h.last?.boot_id == clock.boot_id && clock.uptime >= h.last?.uptime)
        age = clock.uptime-h.last.uptime;
    else if (h.last?.epoch != null && clock.epoch >= h.last.epoch)
        age = clock.epoch-h.last.epoch;
    let result = { schema_version: 1, period, requested_seconds: span, detail_retention_days: 7,
        daily_retention_days: 30, checkpoint_seconds: 900, storage_cap_bytes: HISTORY_CAP,
        daily_cap_bytes: 524288, truncated: h.truncated, recovery: h.recovery,
        generated_at: clock.epoch, period_end: 'query_time', query_clock: clock,
        latest_sample: h.last == null ? null : { epoch: h.last.epoch, uptime: h.last.uptime, boot_id: h.last.boot_id },
        snapshot_age_seconds: age, wall_time_trusted: h.last?.trusted == true,
        wall_time_quality: h.last?.trusted ? 'trusted' : (h.last?.epoch != null ? 'unconfirmed' : 'unknown'),
        reboot_gaps: 0, observation_gaps:0, components: {}, daily: h.daily, events: [],
        incident_counts:{opened:0,recovered:0,changed:0} };
    for (let event in h.events) {
        let age=event.observed_boot_id==clock.boot_id && type(event.observed_uptime)=='int'
            ? clock.uptime-event.observed_uptime : clock.epoch>=1700000000 ? clock.epoch-event.at : null;
        if(age==null || age<0 || age>span) continue;
        push(result.events,event);
        if(event.event=='OPEN') result.incident_counts.opened++;
        else if(event.event=='RECOVERED') result.incident_counts.recovered++;
        else result.incident_counts.changed++;
    }
    for (let spec in COMPONENTS) result.components[spec.name] = { covered_seconds: 0, unknown_seconds: 0,
        ok_seconds: 0, down_seconds: 0, degraded_seconds: 0 };
    for (let r in h.records) {
        let age = r.boot_id == clock.boot_id && clock.uptime >= r.end_uptime ? clock.uptime-r.end_uptime : null;
        if (r.boot_id != clock.boot_id && clock.epoch >= 1700000000 && r.end_epoch != null)
            age = clock.epoch-r.end_epoch;
        if (age == null || age < 0 || age >= span) continue;
        if (r.gap) { result.observation_gaps++; if(r.gap_reason=='boot') result.reboot_gaps++; continue; }
        let kept_seconds = min(r.seconds, span-age);
        let removed = r.seconds-kept_seconds;
        for (let spec in COMPONENTS) {
            let a = r.components?.[spec.name]; let t = result.components[spec.name];
            let covered = max(0, (a?.covered_seconds ?? 0)-removed);
            t.covered_seconds += covered;
            t.unknown_seconds += kept_seconds-covered;
            if (a?.state == 'OK') t.ok_seconds += covered;
            if (a?.state == 'DOWN') t.down_seconds += covered;
            if (a?.state == 'DEGRADED') t.degraded_seconds += covered;
        }
    }
    for (let spec in COMPONENTS) {
        let t = result.components[spec.name];
        t.unobserved_seconds = max(0, span-t.covered_seconds-t.unknown_seconds);
        t.availability_percent = t.covered_seconds > 0 ? 100*t.ok_seconds/t.covered_seconds : null;
    }
    if (!human) { print(result, '\n'); return 0; }
    print(`Окно до момента запроса; возраст последнего наблюдения: ${age == null ? 'неизвестен' : `${int(age)}с`}\n`);
    print(`История: ${period == 'week' ? 'неделя' : 'сутки'}; часы: ${result.wall_time_quality}; разрывы: ${result.observation_gaps}\n`);
    for (let spec in COMPONENTS) {
        let t = result.components[spec.name];
        print(`${spec.label}: OK ${int(t.ok_seconds)}с; DOWN ${int(t.down_seconds)}с; DEGRADED ${int(t.degraded_seconds)}с; покрытие ${int(t.covered_seconds)}с; UNKNOWN ${int(t.unknown_seconds)}с; нет наблюдений ${int(t.unobserved_seconds)}с\n`);
    }
    print(`Подтверждено сбоев: ${result.incident_counts.opened}; восстановлений: ${result.incident_counts.recovered}\n`);
    for(let i=max(0,length(result.events)-8); i<length(result.events); i++) {
        let event=result.events[i];
        let kind=event.event=='OPEN'?'сбой':event.event=='RECOVERED'?'восстановление':'изменение';
        print(`${event.component}: ${kind}; ID ${incident_chat_code(event.incident_id)}\n`);
    }
    if (result.truncated) print('Полнота сокращена лимитом хранения или ошибкой записи\n');
    return 0;
}
// AGT-001: optional local-only snapshot, under the existing incident tick lock.
// Never copy raw reasons, routes, addresses, configuration, or other components.
function signum_uuid(value) {
    return type(value) == 'string' &&
        match(value, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/) != null;
}

function signum_counter(value) {
    return type(value) == 'int' && value >= 0 && value <= 9007199254740991;
}

function signum_snapshot(health) {
    let invalid = {schema_version:1, observation:{schema_version:1,valid:false}, components:{}};
    let e = health?.observation;
    let boot = trim(fs.readfile('/proc/sys/kernel/random/boot_id') ?? '');
    let uptime_raw = split(trim(fs.readfile('/proc/uptime') ?? ''), ' ')[0];
    if (!match(uptime_raw, /^[0-9]+\.[0-9]+$/)) return invalid;
    let uptime = int(uptime_raw);
    if (health?.schema_version !== 1 || e?.schema_version !== 1 || e.valid !== true ||
        e.gap_before === true || !signum_uuid(boot) || e.boot_id !== boot ||
        !signum_uuid(e.incarnation) || e.incarnation !== getenv('HG_MONITOR_INCARNATION') ||
        !signum_counter(e.sequence) || e.sequence < 1 || e.sequence > 999999999999 ||
        sprintf('%d',e.sequence) !== getenv('HG_MONITOR_SEQUENCE') ||
        type(e.context) != 'string' || !match(e.context,/^[0-9a-f]{64}$/) ||
        !signum_counter(e.started_uptime) || !signum_counter(e.finished_uptime) ||
        e.started_uptime > e.finished_uptime || e.finished_uptime-e.started_uptime > 35 ||
        e.finished_uptime > uptime || uptime-e.finished_uptime >= 120)
        return invalid;

    let output = {schema_version:1, observation:{
        schema_version:1, valid:true, boot_id:boot, incarnation:e.incarnation,
        sequence:e.sequence, started_uptime:e.started_uptime, finished_uptime:e.finished_uptime,
        context:e.context
    }, components:{}, external_evidence:{}};
    for (let name in ['wan','main','torrent','dns']) {
        let c = health.components?.[name];
        let s = c?.sample;
        output.components[name] = {state:'UNKNOWN'};
        if (s?.valid !== true || s.source !== 'live_probe' ||
            s.boot_id !== boot || s.context !== e.context ||
            !signum_counter(s.checked_uptime) || !signum_counter(s.expires_uptime) ||
            s.checked_uptime < e.started_uptime || s.checked_uptime > e.finished_uptime ||
            s.expires_uptime !== s.checked_uptime + 120 || uptime >= s.expires_uptime ||
            s.id !== boot + ':' + e.incarnation + ':' + e.sequence + ':' + name ||
            !(c.state in {OK:true,DOWN:true,DEGRADED:true,DISABLED:true}))
            continue;
        if (name == 'wan' && c.state == 'OK') {
            let direct = health.external_evidence?.direct_egress;
            if (direct?.state !== 'OK' || direct.source !== 'live_probe' ||
                type(direct.probe_attempts) != 'int' || direct.probe_attempts < 1)
                continue;
            output.external_evidence.direct_egress = {state:'OK',source:'live_probe',probe_attempts:1};
        }
        output.components[name] = {state:c.state,sample:{
            valid:true,source:'live_probe',boot_id:boot,context:e.context,
            checked_uptime:s.checked_uptime,expires_uptime:s.expires_uptime,id:s.id
        }};
    }
    return output;
}

function signum_private_file(info, uid) {
    return info?.type == 'file' && info.uid == uid && (info.mode & 0777) == 0600;
}

function signum_write(health, target, staging, uid) {
    // Fixed staging filename is safe in a private directory with one writer lock.
    // A crash cannot accumulate temporary files. Never follow a symlink.
    let previous = fs.lstat(target);
    let pending = fs.lstat(staging);
    if (previous != null && !signum_private_file(previous,uid)) return false;
    if (pending != null && (!signum_private_file(pending,uid) || !fs.unlink(staging))) return false;
    let raw = sprintf('%J\n',signum_snapshot(health));
    if (length(raw) > 8192) return false;
    let file = fs.open(staging,'w',0600);
    if (!file) return false;
    let written;
    try { written = file.write(raw); }
    catch (err) { file.close(); return false; }
    file.close();
    let stored = fs.lstat(staging);
    return written != null && signum_private_file(stored,uid) &&
        stored.size == length(raw) && fs.rename(staging,target);
}

function signum_publish(health) {
    if (getenv('HG_SIGNUM_EXPORT') !== '1' || getenv('HG_MONITOR_ACTIVE') !== '1') return;
    let target, staging, uid, trusted = false;
    try {
        uid = fs.stat('/proc/self')?.uid;
        let parent = fs.lstat(RUNTIME_DIR);
        if (type(uid) == 'int' && parent?.type == 'directory' && parent.uid == uid &&
            (parent.mode & 0022) == 0) {
            let directory = RUNTIME_DIR + '/signum';
            if (fs.lstat(directory) == null) fs.mkdir(directory,0700);
            let info = fs.lstat(directory);
            if (info?.type == 'directory' && info.uid == uid && (info.mode & 0777) == 0700) {
                trusted = true;
                target = directory + '/health.json';
                staging = directory + '/health.next';
                if (signum_write(health,target,staging,uid)) return;
            }
        }
    }
    catch (err) {}
    // Fail closed on publication errors; leave local incident processing untouched.
    // Do not unlink an unexpected file type or follow any symlink.
    if (trusted) {
        try {
            if (staging != null && signum_private_file(fs.lstat(staging),uid)) fs.unlink(staging);
            if (target != null && signum_private_file(fs.lstat(target),uid)) fs.unlink(target);
        }
        catch (err) {}
    }
    warn('incidents: SIGNUM snapshot unavailable\n');
}

function tick() {
    let lock = acquire_tick_lock();

    if (lock == null)
        return 73;

    // Compaction recovery belongs to notifications and must finish before any append.
    if (fs.stat(STATE_DIR + '/notification-compaction.json') != null) {
        signum_publish(null);
        lock.close();
        warn('incidents: notification compaction recovery required\n');
        return 70;
    }

    // Delivery projection is strict: repair a power-loss tail before any new
    // append can join it. The incident lock excludes producers and compaction.
    if(!repair_journal_tail()) {
        signum_publish(null);
        lock.close(); warn('incidents: journal tail recovery failed\n'); return 70;
    }

    let health = fetch_health();

    if (health == null) {
        signum_publish(null);
        lock.close();
        return 70;
    }

    let now = int(health?.generated_at?.epoch ?? time());

    if (now <= 0)
        now = time();

    let runtime = load_runtime();
    let active = load_active_incidents();
    let events = [];

    let e = health?.observation;
    if (e != null) {
        let p = runtime.observation;
        let missing=p!=null && p.boot_id==e.boot_id && p.incarnation==e.incarnation &&
            type(p.sequence)=='int' && type(e.sequence)=='int' &&
            (e.sequence>p.sequence+1 || e.sequence<p.sequence);
        if(missing) e.gap_before=true;
        if (missing || p?.boot_id != e.boot_id || p?.context != e.context ||
            (getenv('HG_MONITOR_INCARNATION') != null && p?.incarnation != e.incarnation)) runtime.candidates = {};
        runtime.observation = e;
    }
    for (let spec in COMPONENTS) {
        let c = gated_component(spec, health, runtime);
        if (c != null) process_component(spec, c, now, runtime, active, events);
    }
    for (let event in events) {
        if (e != null) {
            event.observed_boot_id = e.boot_id;
            event.observed_uptime = e.finished_uptime;
            event.wall_time_trusted = e.wall_time_trusted == true;
        }
    }

    // Journal является persistent source of truth. Runtime counters сохраняем
    // только после успешного append transition events.
    if (!append_events(events)) {
        signum_publish(null);
        lock.close();
        return 70;
    }

    record_recovery_review(health, runtime, now);
    let history_ok = record_history(health, now, events);

    runtime.updated_at = now;
    ensure_runtime_dir();

    if (!atomic_write_json(RUNTIME_FILE, runtime)) {
        signum_publish(null);
        lock.close();
        return 70;
    }

    signum_publish(health);

    let count = active_count(active);

    print(`incidents: tick ok observations=${length(COMPONENTS)} events=${length(events)} active=${count}\n`);

    for (let event in events)
        print(`incidents: ${event.event} ${event.component} ${event.state} ${event.reason}\n`);

    lock.close();
    // Measurement and confirmed event/runtime commits already succeeded.
    // A history checkpoint failure must not suppress delivery of those events.
    if(!history_ok) warn('incidents: history degraded; observations committed\n');
    return history_ok ? 0 : 75;
}

function show_human() {
    let runtime = load_runtime();
    let active = load_active_incidents();
    let count = active_count(active);

    print('CUDY Home Gateway — incidents\n\n');
    print(`Active incidents: ${count}\n`);
    print(`Thresholds: open=${OPEN_THRESHOLD}, change=${CHANGE_THRESHOLD}, recovery=${RECOVERY_THRESHOLD}\n\n`);

    if (count) {
        print('Active\n');

        for (let spec in COMPONENTS) {
            let incident = active[spec.name];

            if (type(incident) != 'object')
                continue;

            print(`  ${spec.label}: ${incident.state} ${incident.reason}`);
            print(` [${incident.incident_id}]\n`);
        }

        print('\n');
    }

    print('Candidates\n');

    for (let spec in COMPONENTS) {
        let c = candidate(runtime, spec.name);
        print(`  ${spec.label}: ${c.state} x${int(c.count ?? 0)} ${c.reason ?? 'unknown'}\n`);
    }

    print(`\nJournal: ${JOURNAL_FILE}`);
    print(fs.stat(JOURNAL_FILE) == null ? ' (empty)\n' : '\n');

    return 0;
}

function show_json() {
    let runtime = load_runtime();
    let active = load_active_incidents();

    let output = {
        schema_version: 1,
        active_count: active_count(active),
        thresholds: {
            open: OPEN_THRESHOLD,
            change: CHANGE_THRESHOLD,
            recovery: RECOVERY_THRESHOLD
        },
        active,
        runtime,
        journal: {
            path: JOURNAL_FILE,
            exists: fs.stat(JOURNAL_FILE) != null
        }
    };

    print(output, '\n');
    return 0;
}

function selftest_observation(state, reason) {
    return {
        state,
        role: 'core',
        reason
    };
}

function run_selftest() {
    let review_runtime = {};
    let example = {
        observation: { schema_version: 1, boot_id: 'boot', context: 'ctx', finished_uptime: 3, valid: true },
        components: {
            wan: { sample: { id: 'wan', boot_id: 'boot', context: 'ctx', checked_uptime: 1, expires_uptime: 5, valid: true } },
            main: { sample: { id: 'main', boot_id: 'boot', context: 'ctx', checked_uptime: 2, expires_uptime: 5, valid: true } }
        }
    };
    record_recovery_review(example, review_runtime, 1);
    record_recovery_review(example, review_runtime, 2);
    if (length(review_runtime.recovery_reviews) != 1)
        return 1;
    let runtime = empty_runtime();
    let active = {};
    let events = [];
    let spec = { name: 'main', role: 'core', label: 'MAIN' };

    process_component(spec, selftest_observation('DEGRADED', 'probe'), 100, runtime, active, events);
    process_component(spec, selftest_observation('DEGRADED', 'probe'), 101, runtime, active, events);

    if (length(events) != 0 || active_count(active) != 0)
        return 1;

    process_component(spec, selftest_observation('DEGRADED', 'probe'), 102, runtime, active, events);

    if (length(events) != 1 ||
        events[0]?.event != 'OPEN' ||
        active?.main?.state != 'DEGRADED')
        return 1;

    events = [];
    process_component(spec, selftest_observation('UNKNOWN', 'unknown'), 103, runtime, active, events);

    if (length(events) != 0 || active?.main?.state != 'DEGRADED')
        return 1;

    process_component(spec, selftest_observation('DOWN', 'xray'), 104, runtime, active, events);
    process_component(spec, selftest_observation('DOWN', 'xray'), 105, runtime, active, events);

    if (length(events) != 0 || active?.main?.state != 'DEGRADED')
        return 1;

    process_component(spec, selftest_observation('DOWN', 'xray'), 106, runtime, active, events);

    if (length(events) != 1 ||
        events[0]?.event != 'STATE_CHANGED' ||
        active?.main?.state != 'DOWN')
        return 1;

    events = [];
    process_component(spec, selftest_observation('OK', 'ready'), 107, runtime, active, events);

    if (length(events) != 0 || active?.main?.state != 'DOWN')
        return 1;

    process_component(spec, selftest_observation('OK', 'ready'), 108, runtime, active, events);

    if (length(events) != 1 ||
        events[0]?.event != 'RECOVERED' ||
        active_count(active) != 0)
        return 1;

    print('incidents-selftest: PASS\n');
    return 0;
}

function valid_rank_receipt(input, now) {
    let report = input.report;
    let receipt = report?.receipt;
    let expected = input.expected;
    return receipt?.schema_version == 1 && receipt.exit_code == 0 &&
        type(expected?.provider_sha256) == 'string' &&
        match(expected.provider_sha256, /^[a-f0-9]{64}$/) != null &&
        receipt.provider_sha256 == expected.provider_sha256 &&
        type(expected?.summary_sha256) == 'string' &&
        match(expected.summary_sha256, /^[a-f0-9]{64}$/) != null &&
        receipt.summary_sha256 == expected.summary_sha256 &&
        type(expected?.boot_id) == 'string' &&
        match(expected.boot_id, /^[a-f0-9-]{36}$/) != null &&
        receipt.boot_id == expected.boot_id &&
        type(receipt.run_id) == 'string' && match(receipt.run_id, /^[0-9]{8}-[0-9]{6}$/) != null &&
        receipt.context_before == input.context && receipt.context_after == input.context &&
        type(receipt.started_at) == 'int' && receipt.started_at > 0 &&
        type(receipt.finished_at) == 'int' && receipt.finished_at == report.generated_at &&
        receipt.finished_at >= receipt.started_at && receipt.finished_at <= now;
}

function auto_uuid(value) {
    return type(value) == 'string' &&
        match(value, /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/) != null;
}

function auto_node(value) {
    return type(value) == 'string' && match(value, /^[A-Za-z0-9_]{1,64}$/) != null;
}

function auto_episode(value) {
    return type(value) == 'string' && match(value, /^main-[0-9]{1,160}$/) != null;
}

function valid_auto_ledger(ledger) {
    if (ledger?.schema_version !== 1 || !('episode_id' in ledger) || !('last_attempt' in ledger) ||
        type(ledger.attempted) != 'array' || length(ledger.attempted) > 3)
        return false;
    if (!length(ledger.attempted))
        return ledger.episode_id == null && ledger.last_attempt == null;
    if (!auto_episode(ledger.episode_id) || !auto_uuid(ledger.last_attempt?.boot_id) ||
        type(ledger.last_attempt.uptime) != 'int' || ledger.last_attempt.uptime < 0)
        return false;
    let seen = [];
    for (let node in ledger.attempted) {
        if (!auto_node(node) || index(seen, node) >= 0) return false;
        push(seen, node);
    }
    return true;
}

function auto_evidence_reason(input) {
    if (type(input.observations) != 'array' || length(input.observations) != 3)
        return 'missing_observations';
    let previous;
    for (let observation in input.observations) {
        let scope = observation?.observation;
        if (observation?.schema_version !== 1 || scope?.schema_version !== 1 || scope?.valid !== true ||
            scope.boot_id != input.boot_id || scope.context != input.context || !auto_uuid(scope.incarnation) ||
            type(scope.sequence) != 'int' || scope.sequence < 1 ||
            type(scope.started_uptime) != 'int' || scope.started_uptime < 0 ||
            type(scope.finished_uptime) != 'int' || scope.finished_uptime < scope.started_uptime ||
            scope.finished_uptime - scope.started_uptime > 35 || scope.finished_uptime > input.now_uptime ||
            scope.finished_uptime < input.incident.opened_uptime || input.now_uptime - scope.finished_uptime > 120)
            return 'invalid_observation';
        if (previous && (previous.incarnation != scope.incarnation || previous.sequence + 1 != scope.sequence ||
            previous.finished_uptime > scope.started_uptime || previous.finished_uptime >= scope.finished_uptime))
            return 'discontinuous_observations';
        previous = scope;
        for (let name in ['wan', 'main']) {
            let c = observation.components?.[name];
            let sample = c?.sample;
            if (!valid_sample(c, scope) || sample.valid !== true || sample.source != 'live_probe' ||
                sample.id != `${scope.boot_id}:${scope.incarnation}:${scope.sequence}:${name}` ||
                sample.checked_uptime != scope.finished_uptime ||
                sample.expires_uptime - sample.checked_uptime !== 120 || input.now_uptime >= sample.expires_uptime)
                return 'stale_or_unbound_sample';
        }
        let wan = observation.external_evidence?.direct_egress;
        let main = observation.external_evidence?.main_egress;
        for (let probe in [wan, main]) {
            if (probe?.source != 'live_probe' || probe?.freshness != 'live' ||
                type(probe.checked_at) != 'int' || probe.checked_at <= 0 ||
                type(probe.age_seconds) != 'int' || probe.age_seconds < 0 || probe.age_seconds > 120 ||
                type(probe.probe_attempts) != 'int' || probe.probe_attempts < 1 || probe.probe_attempts > 2 ||
                probe.secondary_attempted !== (probe.probe_attempts == 2))
                return 'incomplete_egress_evidence';
        }
        if (observation.components.wan.state != 'OK' || wan.state != 'OK')
            return 'wan_unavailable';
        if (observation.components.main.state == 'OK' || main.state == 'OK')
            return 'main_usable';
        if (index(['DEGRADED', 'DOWN'], observation.components.main.state) < 0 ||
            index(['UNKNOWN', 'DOWN'], main.state) < 0 || main.probe_attempts != 2)
            return 'main_failure_unconfirmed';
    }
    return null;
}

function recovery_order(input, now) {
    let allowed = input?.allowed;
    if (input?.schema_version != 1 || type(allowed) != 'array' || length(allowed) > 32)
        return null;
    let order = [];
    for (let id in allowed) {
        if (type(id) != 'string' || match(id, /^[a-zA-Z0-9_]{1,64}$/) == null ||
            index(order, id) >= 0)
            return null;
        push(order, id);
    }

    let report = input.report;
    if (report?.complete != true || report?.schema_version != 1 || !valid_rank_receipt(input, now) ||
        type(input.context) != 'string' || match(input.context, /^[a-f0-9]{64}$/) == null ||
        report.context != input.context || type(report.generated_at) != 'int' ||
        report.generated_at <= 0 || report.generated_at > now ||
        now - report.generated_at > 21600 || type(report.ranked) != 'array' ||
        length(report.ranked) > 128)
        return { schema_version: 1, source: 'configured', order };

    let ranked = [];
    let seen = [];
    for (let row in report.ranked) {
        if (type(row?.id) != 'string' || match(row.id, /^[a-zA-Z0-9_]{1,64}$/) == null ||
            type(row.eligible) != 'bool' || index(seen, row.id) >= 0)
            return { schema_version: 1, source: 'configured', order };
        push(seen, row.id);
        if (row.eligible && index(allowed, row.id) >= 0)
            push(ranked, row.id);
    }
    if (length(ranked) == 0)
        return { schema_version: 1, source: 'configured', order };
    for (let id in allowed)
        if (index(ranked, id) < 0)
            push(ranked, id);
    return { schema_version: 1, source: 'vtest', order: ranked };
}

// This proposes a live candidate probe. Only the caller under the writer lock
// may durably reserve it; the resulting candidate still needs transaction preflight.
function main_auto_policy(input) {
    let result = { schema_version: 1, decision: 'HOLD', reason: 'invalid_request',
        candidate: null, source: null, reservation: null, changes_applied: false };
    if (input?.schema_version !== 1 || type(input?.enabled) != 'bool') return result;
    if (!input.enabled) { result.reason = 'disabled'; return result; }
    if (input.owner !== 'exclusive') { result.reason = 'ownership_unconfirmed'; return result; }
    if (!auto_uuid(input.boot_id) || type(input.context) != 'string' || match(input.context, /^[a-f0-9]{64}$/) == null ||
        type(input.now_uptime) != 'int' || input.now_uptime < 0 || type(input.now_epoch) != 'int' ||
        input.now_epoch < 0 || !auto_node(input.active) || type(input.allowed) != 'array' ||
        !length(input.allowed) || length(input.allowed) > 3) return result;
    let incident = input.incident;
    if (incident?.component != 'main' || !auto_episode(incident.incident_id) ||
        index(['DEGRADED','DOWN'], incident.state) < 0 || incident.opened_boot_id != input.boot_id ||
        incident.opened_context != input.context || type(incident.opened_uptime) != 'int' ||
        incident.opened_uptime < 0 || incident.opened_uptime > input.now_uptime) {
        result.reason = 'incident_unconfirmed'; return result;
    }
    let ledger = input.ledger;
    if (!valid_auto_ledger(ledger)) { result.reason = 'invalid_ledger'; return result; }
    let reason = auto_evidence_reason(input);
    if (reason) { result.reason = reason; return result; }
    let last = ledger.last_attempt;
    if (last != null) {
        // On a different boot, current uptime is a lower bound on elapsed time.
        // A wall clock correction cannot shorten this interval.
        let elapsed = last.boot_id == input.boot_id ? input.now_uptime - last.uptime : input.now_uptime;
        if (elapsed < 900) { result.reason = elapsed < 0 ? 'invalid_ledger' : 'cooldown'; return result; }
    }
    let attempts = ledger.episode_id == incident.incident_id ? slice(ledger.attempted) : [];
    if (length(attempts) == 3) { result.reason = 'attempt_limit'; return result; }
    let ranked = recovery_order({
        schema_version: 1, allowed: input.allowed, context: input.context, report: input.report,
        expected: input.expected?.boot_id == input.boot_id ? input.expected : null
    }, input.now_epoch);
    if (ranked == null) return result;
    for (let node in ranked.order)
        if (lc(node) == 'examplenode') { result.reason = 'placeholder_candidate'; return result; }
    for (let node in ranked.order) {
        if (node == input.active || index(attempts, node) >= 0) continue;
        push(attempts, node);
        result.decision = 'PROBE_CANDIDATE';
        result.reason = 'confirmed_main_failure';
        result.source = ranked.source;
        result.candidate = node;
        result.reservation = { schema_version: 1, episode_id: incident.incident_id, attempted: attempts,
            last_attempt: {boot_id: input.boot_id, uptime: input.now_uptime} };
        return result;
    }
    result.reason = 'no_untried_candidate';
    return result;
}

function validate_lan_review(input) {
    let expected = input?.expected;
    let receipt = input?.receipt;
    let targets = [ 'https://www.google.com/generate_204', 'https://cp.cloudflare.com/' ];
    if (expected?.phase != 'VERIFYING' || expected?.consumed != false ||
        type(expected.token) != 'string' || match(expected.token, /^[a-f0-9]{32}$/) == null ||
        receipt?.schema_version != 1 || receipt.token != expected.token ||
        type(expected.boot_id) != 'string' || !length(expected.boot_id) ||
        input.boot_id != expected.boot_id || type(expected.apply_uptime) != 'int' ||
        expected.apply_uptime < 0 || type(expected.deadline_uptime) != 'int' ||
        type(input.received_uptime) != 'int' || input.received_uptime < expected.apply_uptime ||
        input.received_uptime >= expected.deadline_uptime ||
        type(receipt.checks) != 'array' || length(receipt.checks) != length(targets))
        return false;
    for (let i = 0; i < length(targets); i++) {
        let probe = receipt.checks[i];
        if (probe?.Target != targets[i] || probe.HTTP != '204' ||
            probe.CurlExit != 0 || probe.Passed != true)
            return false;
    }
    return true;
}

function main_transaction_decision(input) {
    let tx = input?.expected;
    if (tx?.phase != 'VERIFYING' || tx.consumed != false ||
        type(tx.before_sha256) != 'string' || match(tx.before_sha256, /^[a-f0-9]{64}$/) == null ||
        type(tx.applied_sha256) != 'string' || match(tx.applied_sha256, /^[a-f0-9]{64}$/) == null ||
        tx.before_sha256 == tx.applied_sha256 ||
        type(tx.boot_id) != 'string' || !length(tx.boot_id) ||
        type(input.boot_id) != 'string' || !length(input.boot_id) ||
        type(tx.apply_uptime) != 'int' || tx.apply_uptime < 0 ||
        type(tx.deadline_uptime) != 'int' || tx.deadline_uptime <= tx.apply_uptime ||
        type(input.received_uptime) != 'int' || input.received_uptime < 0)
        return 'INVALID_STATE';
    if (input.config_sha256 != tx.applied_sha256)
        return 'STOP_CONFIG_CONFLICT';
    if (input.boot_id != tx.boot_id || input.received_uptime >= tx.deadline_uptime)
        return 'ROLLBACK';
    if (input.received_uptime < tx.apply_uptime)
        return 'INVALID_STATE';
    if (input.socks == 'FAILED')
        return 'ROLLBACK';
    if (input.socks == 'OK' && validate_lan_review(input))
        return 'COMMIT';
    return 'WAIT_FOR_VERIFICATION';
}

function valid_prepared_main(value) {
    return value?.schema_version == 1 && value?.phase == 'PREPARED' &&
        type(value.id) == 'string' && match(value.id, /^[a-f0-9]{32}$/) != null &&
        type(value.before_sha256) == 'string' &&
        match(value.before_sha256, /^[a-f0-9]{64}$/) != null &&
        type(value.candidate) == 'string' &&
        match(value.candidate, /^[a-zA-Z0-9_]{1,64}$/) != null;
}

function main_snapshot_matches(path, expected) {
    let file = fs.lstat(path);
    if (file?.type != 'file' || file.size <= 0 || file.size > 262144 ||
        (file.mode & 0777) != 0600)
        return false;
    let hash = run_command('/usr/bin/sha256sum ' + shellquote(path));
    return hash.code == 0 && substr(hash.output, 0, 64) == expected;
}

function prepare_main_snapshot(path, expected) {
    let config = getenv('HG_MAIN_CONFIG_FILE') || '/etc/config/passwall2';
    let source = fs.lstat(config);
    if (source?.type != 'file' || source.size <= 0 || source.size > 262144)
        return false;
    let hash = run_command('/usr/bin/sha256sum ' + shellquote(config));
    if (hash.code != 0 || substr(hash.output, 0, 64) != expected)
        return false;

    if (fs.lstat(path) != null)
        return main_snapshot_matches(path, expected);

    let result = run_command('umask 077; mktemp ' + shellquote(STATE_DIR + '/main-snapshot.XXXXXX'));
    if (result.code != 0)
        return false;
    let temporary = trim(result.output);
    if (index(temporary, STATE_DIR + '/main-snapshot.') != 0 || fs.lstat(temporary)?.type != 'file')
        return false;
    let copied = run_command('/bin/busybox head -c 262145 ' + shellquote(config) +
        ' > ' + shellquote(temporary));
    if (copied.code != 0 || !main_snapshot_matches(temporary, expected) ||
        run_command('/bin/busybox fsync ' + shellquote(temporary)).code != 0 ||
        !fs.rename(temporary, path)) {
        fs.unlink(temporary);
        return false;
    }
    return run_command('/bin/busybox fsync ' + shellquote(STATE_DIR)).code == 0;
}

function stage_main_config(snapshot, current) {
    if (!prepare_main_snapshot(snapshot, current.before_sha256))
        return null;

    let temporary = run_command('umask 077; mktemp -d ' + shellquote(STATE_DIR + '/main-stage.XXXXXX'));
    if (temporary.code != 0)
        return null;
    let directory = trim(temporary.output);
    if (index(directory, STATE_DIR + '/main-stage.') != 0 || fs.lstat(directory)?.type != 'directory')
        return null;
    let config = directory + '/passwall2';
    let delta = directory + '/delta';
    let overrides = directory + '/overrides';
    let staged_path = STATE_DIR + '/main-intent.candidate';
    let staged = null;
    if (fs.mkdir(delta, 0700) && fs.mkdir(overrides, 0700) &&
        run_command('/bin/cp ' + shellquote(snapshot) + ' ' + shellquote(config)).code == 0 &&
        main_snapshot_matches(config, current.before_sha256)) {
        let uci = '/sbin/uci -q -c ' + shellquote(directory) + ' -C ' + shellquote(overrides) + ' -t ' + shellquote(delta);
        let section = 'passwall2.socks_P8ART';
        let kind = run_command(uci + ' get ' + shellquote('passwall2.' + current.candidate));
        let profile = run_command(uci + ' get ' + shellquote(section));
        let active = run_command(uci + ' get ' + shellquote(section + '.node'));
        if (kind.code == 0 && trim(kind.output) == 'nodes' &&
            profile.code == 0 && trim(profile.output) == 'socks' &&
            active.code == 0 && trim(active.output) != current.candidate &&
            run_command(uci + ' set ' + shellquote(section + '.node=' + current.candidate)).code == 0 &&
            run_command(uci + ' commit passwall2').code == 0 && fs.chmod(config, 0600)) {
            let hash = run_command('/usr/bin/sha256sum ' + shellquote(config));
            let digest = substr(hash.output, 0, 64);
            if (hash.code == 0 && digest != current.before_sha256 &&
                main_snapshot_matches(config, digest) &&
                run_command('/bin/busybox fsync ' + shellquote(config)).code == 0 &&
                fs.rename(config, staged_path) &&
                run_command('/bin/busybox fsync ' + shellquote(STATE_DIR)).code == 0)
                staged = digest;
        }
    }
    fs.unlink(config);
    fs.unlink(delta + '/passwall2');
    fs.rmdir(delta);
    fs.rmdir(overrides);
    fs.rmdir(directory);
    return staged;
}

function persist_main_fixture_phase(path, current, phase) {
    current.phase = phase;
    return atomic_write_json(path, current) &&
        run_command('/bin/busybox fsync ' + shellquote(path)).code == 0 &&
        run_command('/bin/busybox fsync ' + shellquote(STATE_DIR)).code == 0;
}

function main_fixture_uptime() {
    let raw = getenv('HG_MAIN_FIXTURE_UPTIME') ??
        split(trim(fs.readfile('/proc/uptime') ?? ''), ' ')[0];
    return match(raw, /^[0-9]+([.][0-9]+)?$/) != null ? int(raw) : null;
}

function review_applied_main_fixture(current, target, watch) {
    if (current.phase != 'APPLIED')
        return 'STOP_CONFIG_CONFLICT';
    let sample = { socks: 'UNKNOWN' };
    if (!watch) {
        let raw = fs.stdin.read(4097);
        sample = null;
        if (type(raw) == 'string' && length(raw) <= 4096) {
            try { sample = json(raw); } catch (err) {}
        }
    }
    if (type(sample) != 'object' || index([ 'OK', 'FAILED', 'UNKNOWN' ], sample.socks) < 0)
        return 'INVALID_INPUT';

    return main_transaction_decision({
        expected: {
            phase: 'VERIFYING', consumed: false, token: current.token,
            boot_id: current.boot_id, apply_uptime: current.apply_uptime,
            deadline_uptime: current.deadline_uptime,
            before_sha256: current.before_sha256, applied_sha256: current.candidate_sha256
        },
        boot_id: trim(fs.readfile('/proc/sys/kernel/random/boot_id') ?? ''),
        received_uptime: main_fixture_uptime(),
        config_sha256: main_snapshot_matches(target, current.candidate_sha256) ?
            current.candidate_sha256 : null,
        socks: sample.socks,
        receipt: sample.receipt
    });

}

function advance_main_fixture(mode, path, current, snapshot, candidate) {
    // Only the disposable fixture uses these writes. No production apply entry point.
    let temporary_fixture = match(STATE_DIR, /^\/tmp\/hg-main-fixture\.[a-zA-Z0-9_]+$/) != null;
    let vm_marker = fs.lstat('/etc/hg-disposable-vm') != null;
    let isolated_vm = vm_marker && trim(fs.readfile('/etc/hg-disposable-vm') ?? '') == 'HG_NETWORKLESS_OPENWRT_VM_V1' &&
        trim(run_command('/bin/uname -m').output) == 'x86_64';
    let persistent_fixture = STATE_DIR == '/etc/hg-vm-lab/main-boot-fixture' && isolated_vm;
    if ((!temporary_fixture && !persistent_fixture) || current?.candidate_sha256 == null)
        return 70;
    let target = STATE_DIR + '/fixture-passwall2';
    if (getenv('HG_MAIN_CONFIG_FILE') != target)
        return 70;

    let declared_service = index(keys(current), 'fixture_service') >= 0;
    let selected_service = getenv('HG_MAIN_FIXTURE_PROCD');
    let valid_selector = selected_service == null || index([ '0', '1' ], selected_service) >= 0;
    let requested_service = selected_service === '1';
    let fresh = current.phase == 'PREPARED';
    let pending_service = current.fixture_service === true &&
        index([ 'APPLYING', 'RESTORING' ], current.phase) >= 0;
    // Missing is not null or false. A historical non-VM bytes-only fixture
    // may omit this field, but an interrupted service-capable VM cannot
    // infer the previous mode from a missing flag or today's environment.
    let uncertain_mode = !valid_selector ||
        (declared_service && type(current.fixture_service) != 'bool') ||
        (!declared_service && !fresh && (vm_marker || requested_service)) ||
        (current.fixture_service === true && !isolated_vm) ||
        (current.fixture_service === false && requested_service) ||
        (fresh && declared_service && current.fixture_service !== requested_service);
    if (pending_service || uncertain_mode) {
        // Durable pending reserves a possible effect, even when the expected
        // bytes and an unbound loaded hash agree. Preserve the journal and
        // refuse both directions, including after deadline or an env change.
        let known_config = main_snapshot_matches(target, current.before_sha256) ||
            main_snapshot_matches(target, current.candidate_sha256);
        printf('%J\n', { schema_version: 1, status: 'HOLD',
            reason: known_config ? 'SERVICE_UNCONFIRMED' : 'STOP_CONFIG_CONFLICT',
            phase: current.phase });
        return 75;
    }
    // Normalize legacy, demonstrably non-service fixture mode in memory;
    // the next allowed journal transition persists it under the same lock.
    if (!declared_service && !fresh)
        current.fixture_service = false;

    let watch = mode == 'fixture-watch';
    if (watch && current.phase == 'COMMITTED')
        return main_snapshot_matches(target, current.candidate_sha256) ? 0 : 75;
    if (watch && current.phase == 'ROLLED_BACK')
        return main_snapshot_matches(target, current.before_sha256) ? 0 : 75;
    if (watch && index([ 'APPLYING', 'RESTORING' ], current.phase) >= 0)
        mode = 'fixture-restore';
    else if (mode == 'fixture-verify' || watch) {
        let decision = review_applied_main_fixture(current, target, watch);
        switch (decision) {
        case 'ROLLBACK':
            mode = 'fixture-restore';
            break;
        case 'COMMIT':
            return persist_main_fixture_phase(path, current, 'COMMITTED') ? 0 : 70;
        case 'WAIT_FOR_VERIFICATION':
            return watch ? 76 : 75;
        case 'STOP_CONFIG_CONFLICT':
            return 75;
        case 'INVALID_INPUT':
            return 2;
        default:
            return 70;
        }
    }
    let applying = mode == 'fixture-apply';
    let pending = applying ? 'APPLYING' : 'RESTORING';
    let finished = applying ? 'APPLIED' : 'ROLLED_BACK';
    let from = applying ? current.before_sha256 : current.candidate_sha256;
    let to = applying ? current.candidate_sha256 : current.before_sha256;
    if (current.phase == finished)
        return main_snapshot_matches(target, to) ? 0 : 75;
    if (applying ? index([ 'PREPARED', pending ], current.phase) < 0 :
        index([ 'APPLYING', 'APPLIED', pending ], current.phase) < 0)
        return 75;
    let already_written = main_snapshot_matches(target, to);
    if (!already_written && !main_snapshot_matches(target, from))
        return 75;
    if (already_written && current.phase == 'PREPARED')
        return 75;
    if (applying && current.phase == 'PREPARED') {
        let uptime = main_fixture_uptime();
        let token = replace(trim(fs.readfile('/proc/sys/kernel/random/uuid') ?? ''), /-/g, '');
        let boot = trim(fs.readfile('/proc/sys/kernel/random/boot_id') ?? '');
        if (uptime == null || match(token, /^[a-f0-9]{32}$/) == null || !length(boot))
            return 70;
        current.token = token;
        current.boot_id = boot;
        current.apply_uptime = uptime;
        let window = getenv('HG_MAIN_FIXTURE_WINDOW') ?? '30';
        if (match(window, /^[0-9]{1,2}$/) == null || int(window) < 1 || int(window) > 30)
            return 70;
        current.deadline_uptime = uptime + int(window);
        if (requested_service && !isolated_vm)
            return 70;
        // Bind mode to the operation, including the absence of service
        // effects. A later environment toggle cannot reinterpret this.
        current.fixture_service = requested_service;
    }
    if (!persist_main_fixture_phase(path, current, pending))
        return 70;
    if (!already_written) {
        let source = applying ? candidate : snapshot;
        let created = run_command('umask 077; mktemp ' + shellquote(target + '.XXXXXX'));
        if (created.code != 0)
            return 70;
        let temporary = trim(created.output);
        if (index(temporary, target + '.') != 0 || fs.lstat(temporary)?.type != 'file')
            return 70;
        if (run_command('umask 077; /bin/cp ' + shellquote(source) + ' ' + shellquote(temporary)).code != 0 ||
            !main_snapshot_matches(temporary, to) ||
            run_command('/bin/busybox fsync ' + shellquote(temporary)).code != 0 ||
            !main_snapshot_matches(target, from) || !fs.rename(temporary, target)) {
            fs.unlink(temporary);
            return 70;
        }
    }
    if (run_command('/bin/busybox fsync ' + shellquote(STATE_DIR)).code != 0)
        return 70;
    if (current.fixture_service == true) {
        if (!isolated_vm ||
            run_command('timeout -k 2 10 /etc/hg-vm-lab/main-passwall-fixture restart').code != 0)
            return 70;
        let loaded = STATE_DIR + '/fixture-service-hash';
        for (let attempt = 0; attempt < 4 && trim(fs.readfile(loaded) ?? '') != to; attempt++)
            run_command('/bin/busybox sleep 1');
        if (trim(fs.readfile(loaded) ?? '') != to)
            return 70;
    }
    if (!main_snapshot_matches(target, to) || !persist_main_fixture_phase(path, current, finished))
        return 70;
    return 0;
}

function lan_window(current) {
    let boot = trim(fs.readfile('/proc/sys/kernel/random/boot_id') ?? '');
    let now = int(split(trim(fs.readfile('/proc/uptime') ?? ''), ' ')[0]);
    if (current?.phase != 'APPLIED' || current.boot_id !== boot ||
        type(current.token) != 'string' || !match(current.token, /^[0-9a-f]{32}$/) ||
        type(current.apply_uptime) != 'int' || type(current.deadline_uptime) != 'int' ||
        current.deadline_uptime <= current.apply_uptime || now < current.apply_uptime ||
        now >= current.deadline_uptime)
        return null;
    return now;
}

function main_lan_witness(mode, path, current, receipt) {
    let now = lan_window(current);
    let config = getenv('HG_MAIN_CONFIG_FILE') || '/etc/config/passwall2';
    if (now == null || ARGV[2] !== current.id || !main_snapshot_matches(config, current.candidate_sha256))
        return 75;
    if (mode == 'challenge') {
        printf('%J\n', { schema_version: 2, transaction_id: current.id, phase: 'VERIFYING',
            token: current.token, boot_id: current.boot_id, issued_uptime: now, deadline_uptime: current.deadline_uptime });
        return 0;
    }
    if (receipt?.schema_version !== 2 || receipt.transaction_id !== current.id ||
        receipt.boot_id !== current.boot_id || receipt.token !== current.token ||
        type(receipt.checks) != 'array' || length(receipt.checks) != 2)
        return 2;
    let targets = [ 'https://www.google.com/generate_204', 'https://cp.cloudflare.com/' ];
    for (let i = 0; i < length(targets); i++) {
        let probe = receipt.checks[i];
        if (probe?.Target !== targets[i] || probe.HTTP !== '204' ||
            probe.CurlExit !== 0 || probe.Passed !== true)
            return 2;
    }
    let check = run_gateway([ 'main-transaction', 'verify-runtime', current.candidate ]);
    if (check.code != 0 || lan_window(current) == null || !main_snapshot_matches(config, current.candidate_sha256))
        return 75;
    if (!persist_main_fixture_phase(path, current, 'COMMITTED'))
        return 70;
    printf('%J\n', { schema_version: 2, transaction_id: current.id, phase: 'COMMITTED' });
    return 0;
}

function main_intent(mode, receipt) {
    if (fs.lstat(STATE_DIR)?.type != 'directory')
        return 70;
    let path = STATE_DIR + '/main-intent.json';
    let snapshot = STATE_DIR + '/main-intent.passwall2';
    let staged_path = STATE_DIR + '/main-intent.candidate';
    let lock = fs.open(STATE_DIR + '/main-intent.lock', 'ae');
    if (!lock)
        return 70;
    if (lock.lock('xn') == null) {
        lock.close();
        return 75;
    }

    let existing = fs.lstat(path);
    let current = existing?.type == 'file' && existing.size <= 2048 ?
        read_json_file(path, null) : null;
    let rc = 0;
    let fixture_phase = current == null ? null : current.phase;
    let cancelled = fixture_phase == 'CANCELLED';
    let preparing = mode == 'prepare' || mode == 'prepare-stage';
    let prepared_fields = current == null ? null : { ...current, phase: 'PREPARED' };
    if (existing != null && (!valid_prepared_main(prepared_fields) ||
        index([ 'PREPARED', 'APPLYING', 'APPLIED', 'RESTORING', 'ROLLED_BACK', 'COMMITTED', 'CANCELLED' ], fixture_phase) < 0 ||
        (!cancelled && fixture_phase != 'PREPARED' && current.candidate_sha256 == null) ||
        (!cancelled && !main_snapshot_matches(snapshot, current.before_sha256)) ||
        (!cancelled && current.candidate_sha256 != null &&
         (type(current.candidate_sha256) != 'string' || match(current.candidate_sha256, /^[a-f0-9]{64}$/) == null ||
          !main_snapshot_matches(staged_path, current.candidate_sha256))))) {
        rc = 70;
    } else if (mode == 'challenge' || mode == 'confirm') {
        rc = main_lan_witness(mode, path, current, receipt);
        lock.close();
        return rc;
    } else if (mode == 'cancel') {
        if (current == null || ARGV[2] != current.id ||
            index([ 'PREPARED', 'CANCELLED' ], current.phase) < 0)
            rc = 75;
        else if (!persist_main_fixture_phase(path, current, 'CANCELLED'))
            rc = 70;
    } else if (mode == 'fixture-apply' || mode == 'fixture-restore' || mode == 'fixture-verify' || mode == 'fixture-watch') {
        rc = advance_main_fixture(mode, path, current, snapshot, staged_path);
    } else if (current != null && current.phase != 'PREPARED' && !cancelled &&
               (preparing || mode == 'stage')) {
        rc = 75;
    } else if (preparing) {
        let payload;
        let raw = fs.stdin.read(2049);
        if (type(raw) == 'string' && length(raw) <= 2048) {
            try { payload = json(raw); } catch (err) {}
        }
        if (!valid_prepared_main(payload)) {
            rc = 2;
        } else if (!cancelled && current != null && (current.id != payload.id ||
                   current.before_sha256 != payload.before_sha256 ||
                   current.candidate != payload.candidate)) {
            rc = 75;
        } else if (cancelled && (current.id == payload.id ||
                   (fs.lstat(snapshot) != null && !fs.unlink(snapshot)) ||
                   (fs.lstat(staged_path) != null && !fs.unlink(staged_path)))) {
            rc = 75;
        } else if (!prepare_main_snapshot(snapshot, payload.before_sha256)) {
            rc = 70;
        } else {
            if (current == null || cancelled) {
                current = {
                    schema_version: 1, phase: 'PREPARED', id: payload.id,
                    before_sha256: payload.before_sha256, candidate: payload.candidate
                };
                if (!atomic_write_json(path, current))
                    rc = 70;
            }
            if (rc == 0 && (run_command('/bin/busybox fsync ' + shellquote(path)).code != 0 ||
                run_command('/bin/busybox fsync ' + shellquote(STATE_DIR)).code != 0))
                rc = 70;
        }
    }
    if (rc == 0 && (mode == 'stage' || mode == 'prepare-stage')) {
        let digest = current?.phase == 'PREPARED' ? current?.candidate_sha256 : null;
        if (digest == null && current?.phase == 'PREPARED') {
            digest = stage_main_config(snapshot, current);
            if (digest != null) {
                current.candidate_sha256 = digest;
                if (!atomic_write_json(path, current))
                    digest = null;
            }
        }
        if (digest != null &&
            (run_command('/bin/busybox fsync ' + shellquote(path)).code != 0 ||
             run_command('/bin/busybox fsync ' + shellquote(STATE_DIR)).code != 0))
            digest = null;
        if (digest == null) {
            if (mode == 'prepare-stage' && current?.phase == 'PREPARED')
                printf('%J\n', { schema_version: 1, status: 'STAGING_FAILED', transaction_id: current.id, apply_supported: false });
            rc = 70;
        } else if (mode == 'prepare-stage') {
            printf('%J\n', { schema_version: 1, status: 'PREPARED', transaction_id: current.id,
                            apply_supported: false, preflight_passed: true, snapshot_ready: true });
        } else {
            printf('%J\n', { schema_version: 1, candidate_sha256: digest });
        }
    } else if (rc == 0 && (mode == 'public-read' || mode == 'cancel')) {
        printf('%J\n', { schema_version: 1, transaction_id: current?.id,
                        phase: current?.phase, snapshot_ready: current?.phase == 'PREPARED' &&
                            current?.candidate_sha256 != null, apply_supported: false });
    } else if (rc == 0) {
        printf('%J\n', { schema_version: 1, transaction: current });
    }
    lock.close();
    return rc;
}

function watch_main_fixture() {
    for (let attempt = 0; attempt < 34; attempt++) {
        let rc = main_intent('fixture-watch');
        if (rc != 76)
            return rc;
        if (run_command('/bin/busybox sleep 1').code != 0)
            return 70;
    }
    return 70;
}

let rc;

switch (MODE) {
case 'recovery-review':
    let health;
    try { health = json(fs.stdin.read(65536)); } catch (err) {}
    printf('%J\n', {
        schema_version: 1, mode: 'observe', decision: recovery_decision(health),
        changes_applied: false
    });
    rc = 0;
    break;
case 'transaction-prepare':
    rc = main_intent('prepare-stage');
    break;
case 'transaction-cancel':
    rc = main_intent('cancel');
    break;
case 'transaction-challenge':
    rc = main_intent('challenge');
    break;
case 'transaction-confirm':
    // Read the complete small receipt before acquiring the shared journal lock.
    let raw_witness = fs.stdin.read(4097);
    let witness;
    if (type(raw_witness) == 'string' && length(raw_witness) <= 4096) {
        try { witness = json(raw_witness); } catch (err) {}
    }
    rc = type(witness) == 'object' ? main_intent('confirm', witness) : 2;
    break;
case 'transaction-intent':
    rc = main_intent('prepare');
    break;
case 'transaction-fixture-watch':
    rc = watch_main_fixture();
    break;
case 'transaction-fixture-verify':
    rc = main_intent('fixture-verify');
    break;
case 'transaction-fixture-apply':
    rc = main_intent('fixture-apply');
    break;
case 'transaction-fixture-restore':
    rc = main_intent('fixture-restore');
    break;
case 'transaction-stage':
    rc = main_intent('stage');
    break;
case 'transaction-status':
    rc = main_intent('public-read');
    break;
case 'transaction-state':
    rc = main_intent('read');
    break;
case 'transaction-review':
    let transaction;
    let transaction_raw = fs.stdin.read(8193);
    if (type(transaction_raw) == 'string' && length(transaction_raw) <= 8192) {
        try { transaction = json(transaction_raw); } catch (err) {}
    }
    let transaction_decision = main_transaction_decision(transaction);
    printf('%J\n', { schema_version: 1, decision: transaction_decision, changes_applied: false });
    rc = transaction_decision == 'INVALID_STATE' ? 2 : 0;
    break;
case 'lan-review':
    let lan;
    let lan_raw = fs.stdin.read(8193);
    if (type(lan_raw) == 'string' && length(lan_raw) <= 8192) {
        try { lan = json(lan_raw); } catch (err) {}
    }
    let accepted = validate_lan_review(lan);
    printf('%J\n', { schema_version: 1, accepted });
    rc = accepted ? 0 : 2;
    break;
case 'auto-policy':
    let policy_raw = fs.stdin.read(65537);
    let policy_input;
    if (type(policy_raw) == 'string' && length(policy_raw) <= 65536) {
        try { policy_input = json(policy_raw); } catch (err) {}
    }
    printf('%J\n', main_auto_policy(policy_input));
    rc = 0;
    break;
case 'recovery-order':
    let input;
    let raw = fs.stdin.read(32769);
    if (type(raw) == 'string' && length(raw) <= 32768) {
        try { input = json(raw); } catch (err) {}
    }
    let result = recovery_order(input, time());
    if (result != null) printf('%J\n', result);
    rc = result == null ? 2 : 0;
    break;
case 'recovery-history':
    printf('%J\n', { schema_version: 1, reviews: load_runtime().recovery_reviews ?? [] });
    rc = 0;
    break;
case 'history-json':
    rc = history_summary(false);
    break;
case 'history':
    rc = history_summary(true);
    break;
case 'show':
    rc = show_human();
    break;

case 'json':
    rc = show_json();
    break;

case 'tick':
    rc = tick();
    break;

case 'selftest':
    rc = run_selftest();
    break;

default:
    warn('usage: incidents.uc [gateway-path] [show|json|tick|selftest|history|history-json] [day|week]\n');
    rc = 2;
    break;
}

exit(rc);
