'use strict';
import { read_fixture } from './wire.uc';
import { resolve } from './model.uc';
let r = resolve(length(ARGV) ? null : read_fixture()).report;
print(sprintf('%J\n',r));
exit(r.status == 'MATCH' ? 0 : 70);
