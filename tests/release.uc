#!/usr/bin/ucode
// Check the final release attachments without installing or publishing them.
import * as fs from 'fs';
import * as digest from 'digest';
import { ROOT, runCmd, assertEq, suite } from './ucode/harness.uc';

let directory = ARGV[0];
assert(directory, 'usage: ucode -S tests/release.uc <dir>');

function release(args) {
	return runCmd([ 'sh', 'scripts/release.sh', ...args ], { cwd: ROOT });
}

let t = suite('release');

t.test('check_release_bundle', () => {
	let tag = release([ 'tag' ]);
	assert(tag.rc === 0, tag.stderr);
	let version = trim(tag.stdout);
	if (substr(version, 0, 1) == 'v')
		version = substr(version, 1);
	for (let invalid in [ version, 'v' + version + '-test', 'v' + version + '0' ])
		assert(release([ 'check', invalid ]).rc !== 0, invalid);
	let pkg = 'luci-app-consolelive-' + version + '.apk';
	let folder = 'consolelive-' + version;
	let archive = folder + '.tar.gz';
	let assets = sort([ pkg, pkg + '.sha256', archive, archive + '.sha256', 'consolelive.pem' ]);
	let actual = sort(filter(fs.lsdir(directory) || [], n => n != '.' && n != '..'));
	assertEq(actual, assets);
	let notes = release([ 'notes', 'example/repo' ]);
	assert(notes.rc === 0, notes.stderr);
	assert(index(notes.stdout, 'APK 包管理器') >= 0 && !match(notes.stdout, /适用于 OpenWrt [0-9]/));
	let workflow = fs.readfile(ROOT + '/.github/workflows/release.yml');
	let pin = match(workflow, /([a-f0-9]{64})  \$RUNNER_TEMP\/consolelive\.pem/);
	assert(pin, 'missing release key fingerprint');
	for (let name in [ 'README.md', 'README.en.md' ]) {
		let guide = fs.readfile(ROOT + '/' + name);
		for (let suffix in [ '', '.sha256' ])
			assert(index(guide, '/releases/download/v' + version + '/' + archive + suffix + ')') >= 0, name);
		assert(index(guide, pin[1] + '  keys/consolelive.pem') >= 0, name);
		assert(index(notes.stdout, '/blob/v' + version + '/' + name + '#') >= 0, name);
	}
	for (let name in assets) {
		let p = directory + '/' + name;
		assert(fs.lstat(p)?.type == 'file', name);
		assert(index(notes.stdout, '/releases/download/v' + version + '/' + name + ')') >= 0, name);
	}
	for (let name in [ pkg, archive ]) {
		let sum = digest.sha256_file(directory + '/' + name);
		assertEq(fs.readfile(directory + '/' + name + '.sha256'), sum + '  ' + name + '\n');
	}
	let expected = {
		'install.uc': ROOT + '/scripts/install.uc',
		[pkg]: directory + '/' + pkg,
		[pkg + '.sha256']: directory + '/' + pkg + '.sha256',
		'keys/consolelive.pem': directory + '/consolelive.pem'
	};
	let listing = runCmd([ 'tar', '-tzvf', directory + '/' + archive ], { check: true }).stdout;
	let tarNames = [];
	for (let line in split(rtrim(listing, '\n'), '\n')) {
		if (!length(line)) continue;
		// Format: -rwxr-xr-x 0/0 ... consolelive-1.0.0-r1/install.uc
		let m = match(line, /^([-a-z]{10})[[:space:]]+([^[:space:]]+)[[:space:]]+[0-9]+[[:space:]]+[^[:space:]]+[[:space:]]+[^[:space:]]+[[:space:]]+(.+)$/);
		assert(m, 'unexpected tar line: ' + line);
		let perm = m[1], owner = m[2], entry = m[3];
		assert(substr(perm, 0, 1) == '-', 'not a regular file: ' + line);
		assert(owner == '0/0' || owner == 'root/root', 'unexpected owner: ' + owner);
		assert(substr(entry, 0, length(folder) + 1) == folder + '/', entry);
		let rel = substr(entry, length(folder) + 1);
		let wantPerm = rel == 'install.uc' ? '-rwxr-xr-x' : '-rw-r--r--';
		assertEq(perm, wantPerm, 'mode mismatch for ' + rel);
		push(tarNames, entry);
		let extracted = runCmd([ 'tar', '-xzOf', directory + '/' + archive, entry ], { check: true }).stdout;
		assertEq(extracted, fs.readfile(expected[rel]), 'content mismatch for ' + rel);
	}
	assertEq(sort(tarNames), sort(map(keys(expected), k => folder + '/' + k)));
	print('Verified APK, public key, archive, both checksums and release links\n');
});

t.done();
