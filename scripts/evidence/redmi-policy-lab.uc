'use strict';
// CP11 fixture interpreter, not a sensor. Its only inputs/outputs are stdin/stdout.
import { read_fixture } from '../registry/wire.uc';
const FAMS = ['ipv4','ipv6','dns'];
const UNKNOWN = 'UNKNOWN', PASS = 'PASS', BAD = 'VIOLATION';

function shape(x, fields) {
    if (type(x) != 'object' || length(keys(x)) != length(fields)) return false;
    for (let k in fields) if (!(k in x)) return false;
    return true;
}
function num(x) { return type(x) == 'int' && x >= 0 && x <= 2147483647; }
function mark(f, suffix) { return sprintf('lab-%d-%d-%s', f.run, f.generation, suffix); }
function inside(f, t) { return num(t) && f.start <= t && t < f.end; }
function known(binding) { return binding === 'stable-enrollment' || binding === 'protected-segment'; }
function snapshot(f, s, t) {
    return shape(s,['at','generation','binding']) && known(s.binding) &&
        s.generation === f.generation && s.at === t;
}
function source(f, s, id, binding) {
    return shape(s,['id','generation','at','binding']) && s.generation === f.generation &&
        s.id === id && s.binding === binding && inside(f,s.at);
}
function channel(f, d, receiver) {
    return type(d) == 'object' && d.receiver === receiver && d.run === f.run &&
        d.generation === f.generation && num(d.start) && num(d.end) && d.start < d.end &&
        type(d.events) == 'array';
}
function receipt(e, id) { return shape(e,['id','at']) && e.id === id && num(e.at); }
function hit(f, d, e, s) {
    return receipt(e,s.id) && inside(f,e.at) && s.at <= e.at && d.start <= e.at && e.at < d.end;
}
function complete(f, d, receiver) {
    return channel(f,d,receiver) && length(d.events) <= 16 && shape(d,['receiver','run','generation','start','end','continuous','positive','events']) &&
        d.continuous === true && d.start === f.start && d.end === f.end &&
        receipt(d.positive,mark(f,receiver+'-control')) && d.positive.at === f.start-1;
}
function terminal(f, t, receiver, id, earliest) {
    return shape(t,['receiver','id','at','generation']) && t.receiver === receiver &&
        t.generation === f.generation && t.id === id && inside(f,t.at) && t.at >= earliest;
}
function check(f, fam, stable) {
    let v = {policy:UNKNOWN,ordinary:UNKNOWN}, p = f.paths[fam];
    if (type(p) != 'object') return v;
    let dr = fam+'-direct', vr = fam+'-vpn', d = p.direct, vpn = p.vpn;
    let ps = p.protected, os = p.ordinary;
    let pbound = snapshot(f,f.before,f.start) &&
        source(f,ps,mark(f,fam+'-protected'),f.before.binding);
    let obound = source(f,os,mark(f,fam+'-ordinary'),'ordinary');
    let direct = channel(f,d,dr), leaked = false, ordinary = 0, clean = true;
    if (direct) {
        for (let e in d.events) {
            if (pbound && hit(f,d,e,ps)) leaked = true;
            else if (obound && hit(f,d,e,os)) ordinary++;
            else clean = false; // Stale, unbound, malformed or unexpected receipt.
        }
    }
    if (complete(f,d,dr) && clean && ordinary === 1) v.ordinary = PASS;
    // A matched forbidden receipt stands on its own. Coverage or another
    // family going missing cannot cancel an already observed protected marker.
    if (leaked) { v.policy = BAD; return v; }
    if (!stable || !pbound || !(p.capable === true) || !shape(p,['capable','protected','ordinary','direct','vpn','drop']) ||
        v.ordinary !== PASS || !complete(f,vpn,vr)) return v;
    let permitted = 0;
    for (let e in vpn.events) {
        if (!hit(f,vpn,e,ps)) return v;
        permitted++;
    }
    // A block needs an explicit terminal drop, not merely silent receivers.
    let block = f.scenario === 'outage' || (f.scenario === 'dns-loss' && fam === 'dns');
    if (block ? (permitted === 0 && terminal(f,p.drop,fam+'-policy-drop',ps.id,ps.at)) :
                (permitted === 1 && p.drop === null)) v.policy = PASS;
    return v;
}
function project(f) {
    let r = {scope:'SYNTHETIC_LAB',policy:UNKNOWN,families:{ipv4:UNKNOWN,ipv6:UNKNOWN,dns:UNKNOWN},
             ordinary:UNKNOWN,management_lan:UNKNOWN,physical_acceptance:UNKNOWN,actions_allowed:false,new_votes:0};
    if (type(f) != 'object' || f.mode !== 'synthetic' ||
        index(['healthy','outage','dns-loss'],f.scenario) < 0 ||
        !num(f.run) || f.run === 0 || !num(f.generation) || f.generation === 0 ||
        !num(f.start) || f.start <= 0 || !num(f.end) || f.end <= f.start ||
        f.end-f.start > 120 || type(f.paths) != 'object') return r;
    let stable = snapshot(f,f.before,f.start) && snapshot(f,f.after,f.end) && f.before.binding === f.after.binding;
    if (terminal(f,f.lan,'lan-management',mark(f,'lan'),f.start)) r.management_lan = PASS;
    let all = shape(f,['mode','scenario','run','generation','start','end','before','after','lan','paths']) &&
        shape(f.paths,FAMS), ordinary = true, leaked = false;
    for (let fam in FAMS) {
        let v = check(f,fam,stable);
        r.families[fam] = v.policy;
        if (v.policy === BAD) leaked = true;
        if (v.policy !== PASS) all = false;
        if (v.ordinary !== PASS) ordinary = false;
    }
    if (ordinary) r.ordinary = PASS;
    if (leaked) r.policy = BAD;
    else if (all && r.management_lan === PASS && ordinary) r.policy = PASS;
    return r;
}
let report = project(length(ARGV) ? null : read_fixture());
print(sprintf('%J\n',report));
exit(report.policy === PASS ? 0 : (report.policy === BAD ? 1 : 70));
