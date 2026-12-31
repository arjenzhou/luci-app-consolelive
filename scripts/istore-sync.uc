#!/usr/bin/ucode
// Stage a new iStore app-hub directory. Never update a checkout in place.
import * as fs from 'fs';
import { ROOT, working, packageRecipe, rmtree } from './compliance_lib.uc';

function write(path, data) {
	assert(data && fs.writefile(path, data) == length(data) && fs.chmod(path, 0644),
		'cannot write ' + path);
}

function metadata(dir) {
	let fields = packageRecipe();
	let author = match(fields.PKG_MAINTAINER, /^([A-Za-z0-9_-]+) <[^ <>]+>$/);
	assert(author && match(fields.PKG_VERSION, /^[0-9]+\.[0-9]+\.[0-9]+$/) &&
		match(fields.PKG_RELEASE, /^[1-9][0-9]*$/) &&
		match(fields.LUCI_URL, /^https:\/\/[A-Za-z0-9.-]+(\/[A-Za-z0-9._-]+)*\/$/),
		'invalid package metadata');
	fields.AUTHOR = author[1];
	let template = fs.readfile(ROOT + '/istore/Makefile.in');
	let recipe = replace(template, /@([A-Z_]+)@/g, (_, key) => {
		assert(exists(fields, key), 'unknown metadata field ' + key);
		return fields[key];
	});
	assert(fs.mkdir(dir, 0755), 'cannot create metadata directory');
	write(dir + '/Makefile', recipe);
	write(dir + '/logo.png', fs.readfile(ROOT + '/istore/logo.png'));
}

function application(stage, dir) {
	// Use the LuCI export for the exact manifest, entry point modes and hooks.
	assert(fs.mkdir(stage + '/applications', 0755) &&
		system([ ROOT + '/scripts/openwrt-sync.sh', stage ]) === 0, 'LuCI export failed');
	assert(fs.rename(stage + '/applications/luci-app-consolelive', dir), 'cannot stage LuCI package');
	let file = dir + '/Makefile';
	let parts = split(fs.readfile(file), '\ninclude ../../luci.mk\n');
	assert(length(parts) == 2, 'unexpected LuCI include');
	write(file, join('\ninclude $(TOPDIR)/feeds/luci/luci.mk\n', parts));
	write(dir + '/po/zh_Hans/consolelive.po', fs.readfile(ROOT + '/locales/zh_Hans/consolelive.po'));
}

let metaOnly = ARGV[0] == '--meta-only';
if (length(ARGV) != (metaOnly ? 2 : 1) || substr(ARGV[-1], 0, 1) == '-') {
	warn('usage: ucode -S scripts/istore-sync.uc [--meta-only] <staging-directory>\n');
	exit(2);
}

let stage, dest;
try {
	let root = fs.realpath(ARGV[-1]);
	assert(root && fs.lstat(ARGV[-1])?.type == 'directory', 'expected an existing staging directory');
	let apps = root + '/apps';
	dest = apps + '/consolelive';
	assert(fs.lstat(apps)?.type == 'directory' || fs.mkdir(apps, 0755), 'invalid apps directory');
	assert(!fs.lstat(dest), 'apps/consolelive already exists, use a fresh staging directory');
	stage = fs.mkdtemp(apps + '/.consolelive.XXXXXX');
	assert(stage, 'cannot create staging directory');
	let app = stage + '/consolelive';
	if (metaOnly)
		working();
	assert(fs.mkdir(app, 0755), 'cannot create app directory');
	if (!metaOnly)
		application(stage, app + '/luci-app-consolelive');
	metadata(app + '/app-meta-consolelive');
	assert(!fs.lstat(dest) && fs.rename(app, dest), 'cannot publish staged directory');
}
catch (e) {
	if (stage)
		rmtree(stage);
	warn('iStore export failed: ' + e.message + '\n');
	exit(1);
}
rmtree(stage);
print(dest + '\n');
