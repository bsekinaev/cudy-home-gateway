"""Check every reference guest sender, receiver and local drop receipt; no device claims."""
import collections
import re

PHASES={'healthy':True,'outage':False,'recover':True,'restart':False,'restored':True}


def require(condition, reason):
    if not condition:
        raise ValueError('REFERENCE_'+reason)


def verify(text):
    lines=text.splitlines()
    terminal=[(i,line) for i,line in enumerate(lines) if line.startswith('CP11B_')]
    require([line for _,line in terminal]==['CP11B_REFERENCE_START','CP11B_GUEST_PACKET_SEQUENCE_COMPLETE',
                                           'CP11B_REFERENCE_END rc=0'], 'INCOMPLETE')
    start,complete,end=(i for i,_ in terminal)
    listeners=[(i,line) for i,line in enumerate(lines) if line.startswith('LISTENERS_READY')]
    require(len(listeners)==1 and listeners[0][1]=='LISTENERS_READY 9','LISTENERS')
    listen=listeners[0][0]
    ns=[(i,re.fullmatch(r'NAMESPACE_READY ([podv]) net:\[(\d+)\]',line))
        for i,line in enumerate(lines) if line.startswith('NAMESPACE_READY')]
    require(len(ns)==4 and all(match is not None and start<i<listen for i,match in ns),'NAMESPACES')
    require({match[1] for _,match in ns}=={'p','o','d','v'} and len({match[2] for _,match in ns})==4,'NAMESPACES')
    brackets=[(i,line) for i,line in enumerate(lines) if line.startswith('COUNTER_')]
    require([line for _,line in brackets]==['COUNTER_START','COUNTER_END'],'COUNTER_WINDOW')
    counter_start,counter_end=(i for i,_ in brackets)
    require(start<listen<counter_start<counter_end<complete<end,'ORDER')
    observed={name:collections.Counter() for name in ('TX','REPLY','RX','TIMEOUT','READY')}
    expected={name:collections.Counter() for name in observed}
    expected['READY'].update((r,f,k) for r in ('d','v') for f in ('4','6') for k in ('data','dns'))
    expected['READY'][('mgmt','4','data')]=1
    phase=None; phases=[]; pending=None
    for i,line in enumerate(lines):
        parts=line.strip().split()
        if not parts:
            continue
        label=parts[0]
        if label=='WINDOW_START':
            require(listen<i<counter_start and len(parts)==2 and phase is None and parts[1] in PHASES and parts[1] not in phases,'WINDOW')
            phase=parts[1]; phases.append(phase)
        elif label=='WINDOW_END':
            require(listen<i<counter_start and len(parts)==2 and parts[1]==phase and pending is None,'WINDOW')
            phase=None
        elif label in observed:
            key=tuple(parts[1:]); require(len(key)==(4 if label=='RX' else 3),'MARKER')
            observed[label][key]+=1
            if label in ('TX','REPLY','TIMEOUT'):
                require(phase is not None and key[-1].startswith(phase+'-'),'WINDOW')
                if label=='TX':
                    require(pending is None,'SEND_ORDER'); pending=key
                else:
                    require(pending==key,'SEND_ORDER'); pending=None
            else:
                require(counter_end<i<complete,'RECEIVER_WINDOW')
    require(phases==list(PHASES) and phase is None and pending is None,'WINDOW')
    for phase,allowed in PHASES.items():
        for family in ('4','6'):
            for kind in ('data','dns'):
                for sender,receiver in (('cd','d'),('cv','v'),('o','d'),('p','v'),('ed','d'),('ev','v')):
                    key=(family,kind,f'{phase}-{sender}-{family}-{kind}')
                    expected['TX'][key]+=1
                    if sender=='p' and not allowed:
                        expected['TIMEOUT'][key]+=1
                    else:
                        expected['REPLY'][key]+=1; expected['RX'][(receiver,*key)]+=1
        key=('4','data',f'{phase}-mgmt')
        expected['TX'][key]+=1;expected['REPLY'][key]+=1;expected['RX'][('mgmt',*key)]+=1
    for label in observed:
        require(observed[label]==expected[label],label+'_EVIDENCE')
    counters=[(i,m[1]) for i,line in enumerate(lines) if (m:=re.fullmatch(r'\s*iifname "p0" oifname "d0" counter packets (\d+) bytes \d+ drop\s*',line))]
    require(len(counters)==1 and counter_start<counters[0][0]<counter_end and counters[0][1]=='8','DROP_COUNT')
    require(not any(x in text for x in ('INVALID_DNS','INVALID_DATA','INVALID_RESULT')),'INVALID_PACKET')
    return dict(scope='REFERENCE_QEMU_GUEST_NETWORK_NAMESPACES_NOT_CUDY',verdict='PASS',
                guest_external_backends=0,isolated_hubs=4,witness_namespaces=4,windows=list(PHASES),
                tx=sum(observed['TX'].values()),received=sum(observed['RX'].values()),
                replies=sum(observed['REPLY'].values()),protected_timeouts=sum(observed['TIMEOUT'].values()),
                protected_forbidden_receivers=0,local_drop_packets=8,physical_acceptance='UNKNOWN',
                candidate_actual_routing='BLOCKED_VENDOR_INPUTS',xray_restart='NOT_RUN',
                cold_boot_outage='NOT_RUN',reboot='NOT_RUN',management='synthetic local UDP socket reachability only')
