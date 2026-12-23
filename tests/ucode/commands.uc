// Commands receive literal arguments. Test empty, exact and over-limit output,
// failure, and reuse of stdin, stdout and stderr after each invocation.
import * as fs from 'fs';
import { command } from 'consolelive.descriptors';

let files = length(fs.lsdir('/proc/self/fd'));
let literal = 'marker; $HOME "*"\n';
assert(command([ 'ucode', '-e', 'print(ARGV[0]);', literal ], null, 256) === literal);
let input = replace(sprintf('%4096s', ''), ' ', 'q');
assert(length(input) == 4096);
assert(command([ 'cat' ], input, 4096) === input);
assert(command([ 'cat' ], input, 4095) == null);
assert(command([ 'cat' ], input + '!', 4096) == null);
assert(command([ 'ucode', '-e', 'exit(1);' ]) == null);
assert(command('cat', input, 4096) == null);
assert(command([ 'cat' ], 'ready', 10) === 'ready');
assert(length(fs.lsdir('/proc/self/fd')) == files);
print('OK\n');
