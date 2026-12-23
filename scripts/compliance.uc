#!/usr/bin/ucode
// Offline checks for source files, package contents and reachable Git history.
import * as fs from 'fs';
import * as compliance from './compliance_lib.uc';

function main() {
	let mode = null, value = null;
	for (let i = 0; i < length(ARGV); i++) {
		let arg = ARGV[i];
		if (arg == '--metadata' || arg == '--history') {
			if (mode)
				die('usage');
			mode = arg;
		}
		else if (arg == '--installed' || arg == '--hook') {
			if (mode || i + 1 >= length(ARGV))
				die('usage');
			mode = arg;
			value = ARGV[++i];
		}
		else
			die('usage');
	}
	if (mode == '--hook') {
		if (value != 'pre-push' && value != 'pre-receive')
			die('usage');
		compliance.hook(value, fs.stdin.read('all') || '');
	}
	else if (mode == '--history')
		compliance.checkHistory([ trim(compliance.git([ 'rev-parse', '--verify', 'HEAD' ])) ]);
	else if (mode == '--metadata')
		compliance.metadata(fs.stdin.read('all') || '');
	else if (mode == '--installed')
		compliance.installed(value);
	else
		compliance.working();
	print('ConsoleLive checks passed\n');
}

try {
	main();
}
catch (e) {
	let msg = type(e) == 'object' ? e.message : '' + e;
	if (substr(msg, 0, 7) == 'DENIED:')
		warn('ConsoleLive rejected: ' + substr(msg, 7) + '\n');
	else
		warn('ConsoleLive rejected: could not verify all inputs\n');
	exit(1);
}
