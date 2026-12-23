#!/usr/bin/ucode
// Runs before package dependencies have been installed. Only use base ucode and fs.
import * as fs from 'fs';

function requireOk(ok, reason) {
	if (!ok) {
		warn('ConsoleLive: ' + reason + '\n');
		exit(1);
	}
}

let offline = false, reinstall = false, pkg;
for (let arg in ARGV) {
	if (arg == '--offline')
		offline = true;
	else if (arg == '--reinstall')
		reinstall = true;
	else if (arg == '-h' || arg == '--help') {
		print('usage: ucode ./install.uc [--offline | --reinstall] [luci-app-consolelive-*.apk]\n');
		exit(0);
	}
	else {
		requireOk(!pkg && substr(arg, 0, 1) != '-', 'specify a single package');
		pkg = arg;
	}
}

let dir = fs.realpath(sourcepath(0, true)), apk = getenv('APK') || 'apk';
let keys = dir + '/keys', dest = getenv('APK_KEYS_DIR') || '/etc/apk/keys';
let key = keys + '/consolelive.pem', content = fs.readfile(key, 8193);
requireOk(content && length(content) <= 8192 && fs.lstat(key)?.type == 'file' &&
	length(fs.lsdir(keys)) == 1, 'expected the package signing public key only');
if (!pkg) {
	let files = filter(fs.lsdir(dir), name => match(name, /^luci-app-consolelive-.*\.apk$/));
	requireOk(length(files) == 1, 'expected a single ConsoleLive APK');
	pkg = dir + '/' + files[0];
}
requireOk(fs.lstat(pkg)?.type == 'file', 'package not found');
pkg = fs.realpath(pkg);
let name = fs.basename(pkg), checksum = fs.readfile(pkg + '.sha256', 256);
let parts = match(name, /^luci-app-consolelive-([0-9]+(\.[0-9]+)+-r[0-9]+)\.apk$/);
requireOk(parts &&
	match(checksum || '', /^[0-9a-f]{64}  /) && substr(checksum, 66) == name + '\n', 'invalid checksum file');
requireOk(fs.chdir(fs.dirname(pkg)) && system([ 'sha256sum', '-c', name + '.sha256' ]) === 0,
	'checksum failed');
let verify = [ apk, '--keys-dir', keys ];
requireOk(system([ ...verify, 'verify', pkg ]) === 0, 'apk signature check failed');
if (offline || reinstall) {
	let local = [ ...verify, '--no-network', '--repositories-file', '/dev/null' ];
	let add = [ ...local, 'add' ];
	if (reinstall) {
		// A package installed by filename may be unavailable to "apk fix"
		// even with a local index. Reinstall the verified file explicitly.
		requireOk(system([ ...local, 'info', '--installed', 'luci-app-consolelive=' + parts[1] ]) === 0,
			'reinstallation requires the same installed version');
		push(add, '--force-reinstall');
	}
	requireOk(system([ ...add, pkg ]) === 0, 'offline installation failed');
	exit(0);
}

fs.mkdir(dest, 0755);
let tmp = fs.mkdtemp(dest + '/.consolelive-XXXXXX');
requireOk(tmp, 'cannot write to the APK keys directory');
let file = tmp + '/consolelive.pem';
let ok = fs.writefile(file, content) == length(content) && fs.chmod(file, 0644) &&
	fs.rename(file, dest + '/consolelive.pem');
fs.unlink(file);
fs.rmdir(tmp);
requireOk(ok, 'cannot install the public key');
requireOk(system([ apk, 'update' ]) === 0,
	'apk update failed. If dependencies are already installed, run ucode ./install.uc --offline');
requireOk(system([ apk, 'add', pkg ]) === 0, 'installation failed');
