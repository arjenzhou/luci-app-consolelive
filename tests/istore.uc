#!/usr/bin/ucode
// Compare both feed exports without a checkout, SDK or network.
import * as fs from 'fs';
import { ROOT, withTemp, runCmd, assertEq, suite } from './ucode/harness.uc';

let t = suite('istore');
const EXPORT = [ 'ucode', '-S', ROOT + '/scripts/istore-sync.uc' ];

function compare(luci, store, path) {
	let a = luci + path, b = store + path;
	let st = fs.lstat(a);
	assertEq(fs.lstat(b)?.type, st.type, path);
	if (st.type == 'directory') {
		let names = sort(fs.lsdir(a));
		assertEq(sort(fs.lsdir(b)), names, path);
		for (let name in names)
			compare(luci, store, path + '/' + name);
		return;
	}
	assertEq(st.type, 'file');
	assertEq(fs.lstat(b).mode, st.mode, path);
	let expected = fs.readfile(a);
	if (path == '/Makefile') {
		assert(index(expected, 'include ../../luci.mk') >= 0);
		expected = replace(expected, 'include ../../luci.mk', 'include $(TOPDIR)/feeds/luci/luci.mk');
	}
	if (path == '/po/zh_Hans/consolelive.po') {
		assertEq(expected, fs.readfile(ROOT + path));
		expected = fs.readfile(ROOT + '/locales/zh_Hans/consolelive.po');
		assert(index(expected, 'msgstr "项目主页"') >= 0);
	}
	assert(fs.readfile(b) == expected, 'unexpected package difference: ' + path);
}

function checkMetadata(path) {
	assertEq(sort(fs.lsdir(path)), [ 'Makefile', 'logo.png' ]);
	let recipe = fs.readfile(path + '/Makefile');
	let source = fs.readfile(ROOT + '/Makefile');
	for (let key in [ 'PKG_VERSION', 'PKG_RELEASE' ]) {
		let lines = filter(split(source, '\n'), line => index(line, key + ':=') == 0);
		assertEq(length(lines), 1);
		assertEq(filter(split(recipe, '\n'), line => index(line, key + ':=') == 0), lines);
	}
	for (let line in [
		'META_TITLE:=ConsoleLive', 'META_AUTHOR:=arjenzhou',
		'META_DEPENDS:=+luci-app-consolelive +luci-i18n-consolelive-zh-cn',
		'META_LUCI_ENTRY:=/cgi-bin/luci/admin/services/consolelive',
		'META_WEBSITE:=https://arjenzhou.com/consolelive/', 'include ../../meta.mk'
	])
		assert(index(split(recipe, '\n'), line) >= 0, line);
	assert(match(recipe, /\nMETA_DESCRIPTION:=[^\n]+\nMETA_DESCRIPTION\.en:=[^\n]+\n/));
	assert(!match(recipe, /META_(AUTOCONF|TUTORIAL)|@[A-Z_]+@|\n\t/));
	let logo = fs.readfile(path + '/logo.png');
	assert(logo == fs.readfile(ROOT + '/istore/logo.png'));
	assert(length(logo) <= 50 * 1024 && substr(logo, 0, 8) == '\x89PNG\r\n\x1a\n');
	for (let offset in [ 16, 20 ]) {
		let n = 0;
		for (let i = 0; i < 4; i++)
			n = n * 256 + ord(logo, offset + i);
		assert(n > 0 && n <= 256);
	}
}

t.test('test_one_runtime_and_separate_store_metadata', () => {
	withTemp(dir => {
		fs.mkdir(dir + '/applications');
		runCmd([ 'sh', ROOT + '/scripts/openwrt-sync.sh', dir ], { check: true });
		runCmd([ ...EXPORT, dir ], { check: true });
		let app = dir + '/apps/consolelive';
		assertEq(sort(fs.lsdir(app)), [ 'app-meta-consolelive', 'luci-app-consolelive' ]);
		compare(dir + '/applications/luci-app-consolelive', app + '/luci-app-consolelive', '');
		checkMetadata(app + '/app-meta-consolelive');
	});
});

t.test('test_metadata_only_does_not_export_a_second_copy', () => {
	withTemp(dir => {
		runCmd([ ...EXPORT, '--meta-only', dir ], { check: true });
		let app = dir + '/apps/consolelive';
		assertEq(fs.lsdir(app), [ 'app-meta-consolelive' ]);
		checkMetadata(app + '/app-meta-consolelive');
	});
});

t.test('test_never_replace_an_existing_app_or_follow_a_symlink', () => {
	withTemp(dir => {
		let apps = dir + '/apps', dest = apps + '/consolelive';
		fs.mkdir(apps);
		fs.mkdir(dest);
		fs.writefile(dest + '/keep', 'unchanged');
		for (let mode in [ [], [ '--meta-only' ] ])
			assert(runCmd([ ...EXPORT, ...mode, dir ]).rc !== 0);
		assertEq(fs.lsdir(dest), [ 'keep' ]);
		assertEq(fs.readfile(dest + '/keep'), 'unchanged');
		let link = dir + '/linked';
		fs.mkdir(link);
		assert(fs.symlink(dest, link + '/apps'));
		assert(runCmd([ ...EXPORT, link ]).rc !== 0);
		assertEq(fs.lsdir(dest), [ 'keep' ]);
	});
});

t.done();
