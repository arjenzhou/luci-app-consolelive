#!/usr/bin/ucode
// Offline UI catalog checks. No platform accounts or network access.
import * as fs from 'fs';
import { localize, messageMap } from '../scripts/catalog.uc';
import { ROOT, withTemp, mkdirs, runCmd, assertEq, suite } from './ucode/harness.uc';

const LOCAL = ROOT + '/locales/zh_Hans/consolelive.po';
const TEMPLATE = ROOT + '/po/templates/consolelive.pot';
const SCREEN = fs.readfile(ROOT + '/htdocs/livepanel/screen.js');
const VIEW = fs.readfile(ROOT + '/htdocs/luci-static/resources/view/livepanel.js');

function extractKeys(text) {
	return map(match(text, /_\('([^'\\]+)'\)/g) || [], m => m[1]);
}

function hasCjk(text) {
	// UTF-8 CJK Unified Ideographs U+4E00..U+9FFF:
	// E4 B8 80 .. E9 BF BF
	let n = length(text);
	for (let i = 0; i + 2 < n; i++) {
		let b0 = ord(text, i);
		if (b0 >= 0xe4 && b0 <= 0xe9) {
			let b1 = ord(text, i + 1), b2 = ord(text, i + 2);
			if ((b1 & 0xc0) == 0x80 && (b2 & 0xc0) == 0x80) {
				let cp = ((b0 & 0x0f) << 12) | ((b1 & 0x3f) << 6) | (b2 & 0x3f);
				if (cp >= 0x4e00 && cp <= 0x9fff)
					return true;
			}
		}
	}
	return false;
}

function androidStrings(folder) {
	let xml = fs.readfile(ROOT + '/companion/tv/src/main/res/' + folder + '/strings.xml');
	let out = {};
	for (let m in match(xml, /<string name="([^"]+)">([^<]*)<\/string>/g) || []) {
		let val = replace(replace(replace(m[2], /&amp;/g, '&'), /&lt;/g, '<'), /&gt;/g, '>');
		val = replace(replace(val, /\\'/g, "'"), /\\"/g, '"');
		out[m[1]] = val;
	}
	return out;
}

function walkExt(dir, ext, out) {
	for (let e in sort(fs.lsdir(dir) || [])) {
		if (e == '.' || e == '..') continue;
		let full = dir + '/' + e;
		let st = fs.lstat(full);
		if (st.type == 'directory') walkExt(full, ext, out);
		else if (substr(e, -length(ext)) == ext) push(out, full);
	}
}

function viewer(folder) {
	let expected = localize(SCREEN, folder);
	withTemp(temp => {
		let target = temp + '/screen.js';
		fs.writefile(target, SCREEN);
		runCmd([ 'ucode', ROOT + '/viewer_i18n.uc', folder, target ], { check: true });
		assertEq(fs.readfile(target), expected);
	});
	return expected;
}

let t = suite('i18n');

t.test('test_luci_theme_follows_the_host_page', () => {
	for (let name in [ 'consolelive/consolelive.css', 'livepanel/panel.css' ]) {
		let css = fs.readfile(ROOT + '/htdocs/luci-static/resources/' + name);
		assert(index(css, ':root[data-darkmode="true"]') >= 0, name);
		assert(index(css, 'prefers-color-scheme') < 0, name);
	}
});

t.test('test_luci_labels_and_menu_match_template', () => {
	let keySet = {};
	let jsFiles = [];
	walkExt(ROOT + '/htdocs', '.js', jsFiles);
	for (let path in jsFiles) {
		let text = fs.readfile(path);
		assert(!hasCjk(text), path);
		for (let k in extractKeys(text))
			keySet[k] = true;
	}
	assert(!hasCjk(fs.readfile(ROOT + '/htdocs/livepanel/index.html')));
	for (let pair in [ [ 'luci/menu.d', 'title' ], [ 'rpcd/acl.d', 'description' ] ]) {
		let obj = json(fs.readfile(ROOT + '/root/usr/share/' + pair[0] + '/luci-app-consolelive.json'));
		for (let _, item in obj)
			keySet[item[pair[1]]] = true;
	}
	let wantKeys = sort(keys(keySet));
	assertEq(wantKeys, sort(keys(messageMap(TEMPLATE))));
	assertEq(wantKeys, sort(keys(messageMap(LOCAL))));
	let seed = messageMap(ROOT + '/po/zh_Hans/consolelive.po');
	assertEq(wantKeys, sort(keys(seed)));
	for (let k in wantKeys)
		assertEq(seed[k], '');
});

t.test('test_gettext_and_browser_share_the_same_catalog', () => {
	runCmd([ 'msgfmt', '--check', '-o', '/dev/null', LOCAL ], { check: true });
	let values = messageMap(LOCAL);
	for (let k, v in values) {
		let kf = map(match(k, /%[sd]/g) || [], m => m[0]);
		let vf = map(match(v, /%[sd]/g) || [], m => m[0]);
		assertEq(kf, vf, k);
	}
	let localized = viewer(ROOT + '/locales');
	let m = match(localized, /const catalogs = (\{[^\n]*\});/);
	assert(m, 'catalogs not found');
	let labels = json(m[1])['zh-hans'];
	let want = {};
	for (let k in extractKeys(SCREEN))
		want[k] = values[k];
	assertEq(labels, want);
	assert(!exists(labels, 'Platform streaming details'));
	assertEq(viewer(ROOT + '/po'), SCREEN);
});

t.test('test_viewer_skips_unconfirmed_and_contextual_messages', () => {
	withTemp(temp => {
		mkdirs(temp + '/fr');
		fs.writefile(temp + '/fr/consolelive.po',
			'msgid "Discon"\n"nect"\nmsgstr "Décon"\n"nexion"\n\n' +
			'#, fuzzy\nmsgid "Black"\nmsgstr "X"\n\n' +
			'msgctxt "other"\nmsgid "Pop out"\nmsgstr "Y"\n\n' +
			'msgid "Unrelated"\nmsgstr "Z"\n');
		let localized = viewer(temp);
		let m = match(localized, /const catalogs = (\{[^\n]*\});/);
		assertEq(json(m[1]), { fr: { Disconnect: 'Déconnexion' } });
	});
});

t.test('test_demo_indices_match_english_text_and_localized_clients', () => {
	let script = fs.readfile(ROOT + '/root/usr/share/ucode/consolelive/panel.uc');
	let m = match(script, /const SAMPLES = (\[[^\]]*\]);/);
	assert(m, 'SAMPLES not found');
	let samples = json(runCmd([ 'ucode', '-S', '-e', sprintf('print(sprintf("%%J", %s));', m[1]) ], { check: true }).stdout);
	assert(length(samples) > 0);
	let catalog = messageMap(LOCAL);
	let tvEn = androidStrings('values'), tvZh = androidStrings('values-zh');
	for (let source in [ SCREEN, VIEW ]) {
		let block = split(split(source, 'const samples = [')[1], '];')[0];
		let keys = extractKeys(block);
		assertEq(keys, samples);
		let enArr = [], zhArr = [];
		for (let i = 0; i < length(samples); i++) {
			push(enArr, tvEn['sample_' + i]);
			push(zhArr, tvZh['sample_' + i]);
		}
		assertEq(enArr, keys);
		assertEq(zhArr, map(keys, k => catalog[k]));
	}
});

t.test('test_tv_resources_cover_both_languages', () => {
	let en = androidStrings('values'), zh = androidStrings('values-zh');
	assertEq(sort(keys(en)), sort(keys(zh)));
	for (let k in keys(en)) {
		let ef = map(match(en[k], /%[0-9]+\$[ds]/g) || [], m => m[0]);
		let zf = map(match(zh[k], /%[0-9]+\$[ds]/g) || [], m => m[0]);
		assertEq(ef, zf, k);
	}
	let javaFiles = [];
	walkExt(ROOT + '/companion/tv/src/main/java', '.java', javaFiles);
	for (let p in javaFiles)
		assert(!hasCjk(fs.readfile(p)), p);
});

t.test('test_ios_consent_uses_complete_localized_sentences', () => {
	let folder = ROOT + '/companion/ios';
	let controller = fs.readfile(folder + '/CLDouyinController.m');
	assert(!hasCjk(controller));
	let keySet = {};
	for (let m in match(controller, /CLText\(@("[^"]*")\)/g) || [])
		keySet[json(m[1])] = true;
	let wantKeys = sort(keys(keySet));
	for (let language in [ 'en', 'zh-Hans' ]) {
		let table = {};
		for (let line in split(rtrim(fs.readfile(folder + '/' + language + '.lproj/ConsoleLive.strings'), '\n'), '\n')) {
			if (!length(line)) continue;
			let parts = split(rtrim(line, ';'), ' = ');
			let k = json(parts[0]), v = json(parts[1]);
			assertEq(length(split(k, '%@')), length(split(v, '%@')));
			assert(length(v) > 0);
			table[k] = v;
		}
		assertEq(wantKeys, sort(keys(table)));
	}
});

t.test('test_unicode_inputs_checked_before_replacing_the_table', () => {
	let lib = 'root/usr/share/ucode/consolelive/', files = [ 'core.uc', 'text.uc', 'unicode.txt' ];
	withTemp(tmp => {
		mkdirs(tmp + '/scripts');
		mkdirs(tmp + '/' + lib);
		for (let path in [ 'scripts/unicode-data.uc', ...map(files, f => lib + f) ])
			assert(fs.writefile(tmp + '/' + path, fs.readfile(ROOT + '/' + path)));
		let dest = tmp + '/' + lib + 'unicode.txt', original = fs.readfile(dest);
		let generator = [ 'ucode', '-S', tmp + '/scripts/unicode-data.uc' ];
		let pages = split(trim(split(original, '\n--\n')[1]), '\n');
		assertEq(length(pages), 625);
		let folds = 0;
		for (let row in pages)
			folds += length(keys(json(substr(row, index(row, ' ') + 1)).fold || {}));
		assertEq(folds, 1530);
		for (let text in [ null, 'wrong version' ]) {
			if (text)
				fs.writefile(tmp + '/UnicodeData.txt', text);
			let result = runCmd([ ...generator, tmp ]);
			assert(result.rc !== 0 && index(result.stderr, 'UnicodeData.txt') >= 0);
			assertEq(fs.readfile(dest), original);
		}
		let ucd = getenv('UCD_15_1');
		if (ucd) {
			runCmd([ ...generator, ucd ], { check: true });
			assertEq(fs.readfile(dest), original);
		}
	});
});

t.done();
