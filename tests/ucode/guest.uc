// Optional standalone runner for an isolated OpenWrt guest with the package
// installed. Tests import the installed modules, never a second source tree.
import * as fs from 'fs';

let directory = sourcepath(0, true), count = 0;
function run(file, cases, scratch) {
	for (let name in cases) {
		let args = [ 'ucode', '-S', directory + '/' + file + '.uc' ];
		if (scratch) {
			let dir = fs.mkdtemp('/tmp/consolelive-test.XXXXXX');
			assert(dir);
			push(args, dir);
		}
		if (name)
			push(args, name);
		assert(system(args, 15000) === 0, file + ' ' + name);
		count++;
	}
}

run('commands', [ '' ]);
run('accounts', [ 'web', 'bili', 'sessions' ], true);
run('studio', [
	'foreign', 'changed', 'duplicate', 'lost', 'refused', 'pause', 'cancel', 'orphan',
	'normal', 'direct', 'temporary', 'once', 'mobile', 'storage', 'stop_lost'
], true);
run('bili', [ 'room', 'refused', 'deny', 'happy' ]);
run('project', [ 'normal', 'wrong_room', 'delayed', 'expired', 'close_failed', 'denied' ]);
run('chat', [ '' ], true);
print('\n', count, ' guest checks passed\n');
