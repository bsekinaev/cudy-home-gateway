'use strict';
// Offline fixture entry point. No commands, clock, files, sockets, timers or persistent state.
import { read_fixture } from '../registry/wire.uc';
import { project } from './role-evidence.uc';
let report = project(length(ARGV) ? null : read_fixture());
print(sprintf('%J\n', report));
exit(report.capability === 'PASS' ? 0 : (report.capability === 'FAIL' ? 1 : 70));
