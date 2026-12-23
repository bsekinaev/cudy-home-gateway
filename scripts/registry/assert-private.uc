'use strict';
// Test-only entrypoint. Assert private fixture bindings without disclosing them.
import { read_fixture } from './wire.uc';
import { resolve } from './model.uc';
let m = resolve(read_fixture()).bindings;
let ok = m?.MAIN?.active === 'relocated0' && m?.MAIN?.backups?.[0] === 'relocated1' &&
         m?.TORRENT?.active === 'node2' && m?.REDMI?.active === 'node4';
print(sprintf('%J\n',{assertion: ok ? 'PASS' : 'FAIL'}));
exit(ok ? 0 : 1);
