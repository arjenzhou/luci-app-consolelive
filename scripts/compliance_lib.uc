// Offline checks for source files, package contents and reachable Git history.
import * as fs from 'fs';
import * as io from 'io';
import * as digest from 'digest';
import { withStreams } from '../root/usr/share/ucode/consolelive/descriptors.uc';
import { localize, messageMap } from './catalog.uc';

export const ROOT = fs.realpath(sourcepath(0, true) + '/..');
const SOURCES = [ 'root', 'htdocs' ];
const CATALOG = ROOT + '/locales/zh_Hans/consolelive.po';
const LMO = 'usr/lib/lua/luci/i18n/consolelive.zh-cn.lmo';
const DISPLAY = 'www/livepanel/screen.js';
const MAX_SIZE = 1024 * 1024;

// Only these two reviewed rc.common adapters may contain shell in the feed.
const INIT = {
	'root/etc/init.d/consolelive': '88640aa1505b56a21f3d3d8acb1ea06e68c2597f91c15465a96fc4b75593f0e6',
	'root/etc/init.d/livepanel': 'd9c82bb740d5d606c2bb9b2c2927c1824cddbdbefbbb4d41cd15af1e34871004',
};

// Only the published commit may use its previous pair of reviewed scripts.
const HISTORICAL_INIT = {
	'ef64a821588bdbcf8763abb3b000b56a46cd061f': {
		'root/etc/init.d/consolelive': '07514a2861652540009050fbe03ed0859e0d72170af3cba1d401f290455e4d4e',
		'root/etc/init.d/livepanel': '5e7a625a255a7b5458ba08f38704484a3879a0a22e0738792ac20933d29a3a38',
	},
};

export const REVIEWED_MEDIA = {
	'istore/logo.png': [
		10400, '7066bf48ebb1cc3c253de705fb5f437398274a5b0f5830e055ae1bb62e3397d4' ],
	'docs/media/ConsoleLive-preview.webp': [
		6184242, '8a1e7fe663ef922f8fd40e4f663d90e03bb04c235f45a69c28b8039e0a442ec3' ],
	'docs/media/ConsoleLive-preview.en.webp': [
		5405558, 'd458fd4f74d92769bb8ec0c310247700a53c7a8192e90f1f09de81eac91bf9a7' ],
	'docs/screenshots/chat.en.png': [
		105199, '8fb1785dab0028109539d0d9bca1b8151f99cc6d9253c6ef7f08c78a7be28444' ],
	'docs/screenshots/chat.png': [
		109160, '8c2a89a4aa8ac9f692813dad8f8b427c055091bdc6bcd9199b0542a1f2ad2e1b' ],
	'docs/screenshots/lan.en.png': [
		184451, '921681cfffbcbf8193e4b33305e5857bae9c0cacebb67c90ebe8edf75c35304f' ],
	'docs/screenshots/lan.png': [
		227234, 'f878bb3bad61a59d6a8173d1c8ea6b81871078d627c81c538d7e8ce3442248b8' ],
	'docs/screenshots/panel.en.png': [
		87770, 'cff7ce9cdbaa1f439680cd6924178cee3607205eb3b4be3f5bdefef3ddeebb33' ],
	'docs/screenshots/panel.png': [
		80055, '13c3143675c5c257990ebf02a30220bdfb7d22830cd3cda54f32ba065c755e2e' ],
	'docs/screenshots/studio.en.png': [
		172799, '5d8a4841cd0dbec9469c1aa3c07c233256d4cea79e73b42c505a043d05fac181' ],
	'docs/screenshots/studio.png': [
		170504, '7a15217b3ae5b3799225027a0cd5f4d36de68e7628c7445ed9b1c7e6a3abd6c0' ],
};

export const HISTORICAL_MEDIA = {
	...REVIEWED_MEDIA,
	'docs/media/ConsoleLive-preview.webp': [
		[ 6184242, '8a1e7fe663ef922f8fd40e4f663d90e03bb04c235f45a69c28b8039e0a442ec3' ],
		[ 4738514, '457556a99a56cfdf1cd15e935d0c021738e503d7f86f9a220440ca09c9ccc064' ],
		[ 4114040, '43b4bca0b516ba0fd3a0c4d030450ddeaabffc741d7aa326465d022d25b36cab' ],
	],
	'docs/media/ConsoleLive-demo.mp4': [
		28836700, '7ffc0d34b45bfad858102b9842b148e91f64720c469ec4fb23c9c188f8ee3b76' ],
};

// Match implementation and service indicators in every submitted text file,
// including documentation and commit messages. Do not print matched content.
const INDICATORS = [
	[ 'traffic interception', /\bdnat[[:space:]]+(ip[[:space:]]+)?to[[:space:]]+[:0-9$]|\b(t[-_]?proxy|nf[-_]?queue)\b/i ],
	[ 'non-public collection', /web-room\/v[0-9]+\/dM\/gethistory|webcast[_-]?chat[_-]?message|douyinlive(-proto|\/v[0-9])|webcast\/+im\/+fetch/i ],
	[ 'unofficial platform streaming',
		/api\.live\.bilibili\.com\/+room\/+v[0-9]+\/+Room\/+(start|stop)Live|api\.live\.bilibili\.com\/+xlive\/+(app|web)-blink|passport\.bilibili\.com\/+x\/+passport-login\/+|live\.douyin\.com\/+webcast\/+room\/+(create|start)|webcast\.amemv\.com\/+webcast\/+/i ],
	[ 'private sdk symbol', /\bDYLive(SDK|Broadcast|DouyinLogin|Launcher|AppInfoService)\b/i ],
	[ 'chat publication', /helix\/+chat\/+messages|user:write[:_]chat/i ],
	[ 'session material', /(^|[^A-Za-z0-9_])(SESSDATA|sessionid_ss|sessionid|bili_jct)[[:space:]]*=[[:space:]]*[A-Za-z0-9_%+-]{6,}/i ],
	[ 'local workspace path', /(\/+srv\/+projects\/+|\/+home\/+[a-z0-9_.-]+\/+|\/+Users\/+[a-z0-9_.-]+\/+)/i ],
	[ 'embedded credential', /-----BEGIN ([A-Z0-9 ]+ )?PRIVATE KEY-----|(gh[pousr]_|github_pat_)[0-9a-zA-Z_]{24,}/i ],
];

const BLOCKED = /(^|\/)(\.git|\.aws|dist|__pycache__|\.env(\..*)?|node_modules)($|\/)|\.(apk(\.sha256)?|pem|key|jks|p12|pfx|pcap(ng)?|har|log|py[co]|zip|tar|gz|so|jar|aar)$/i;
const OID = /^([0-9a-f]{40}|[0-9a-f]{64})$/;

export function deny(reason) {
	die('DENIED:' + reason);
};

function validUtf8(s) {
	let n = length(s), i = 0;
	while (i < n) {
		let b = ord(s, i);
		if (b < 0x80) { i++; continue; }
		if (b >= 0xc2 && b <= 0xdf) {
			if (i + 1 >= n || (ord(s, i + 1) & 0xc0) != 0x80) return false;
			i += 2;
		}
		else if (b >= 0xe0 && b <= 0xef) {
			if (i + 2 >= n) return false;
			let b1 = ord(s, i + 1), b2 = ord(s, i + 2);
			if ((b1 & 0xc0) != 0x80 || (b2 & 0xc0) != 0x80) return false;
			if (b == 0xe0 && b1 < 0xa0) return false;
			if (b == 0xed && b1 >= 0xa0) return false;
			i += 3;
		}
		else if (b >= 0xf0 && b <= 0xf4) {
			if (i + 3 >= n) return false;
			let b1 = ord(s, i + 1), b2 = ord(s, i + 2), b3 = ord(s, i + 3);
			if ((b1 & 0xc0) != 0x80 || (b2 & 0xc0) != 0x80 || (b3 & 0xc0) != 0x80) return false;
			if (b == 0xf0 && b1 < 0x90) return false;
			if (b == 0xf4 && b1 >= 0x90) return false;
			i += 4;
		}
		else
			return false;
	}
	return true;
}

function isPrintablePath(s) {
	for (let i = 0; i < length(s); i++) {
		let c = ord(s, i);
		if (c < 0x20 || c == 0x7f)
			return false;
	}
	return true;
}

export function checkText(label, data) {
	if (type(data) != 'string' || length(data) > MAX_SIZE || index(data, chr(0)) >= 0)
		deny(label + ': binary or oversize data');
	if (!validUtf8(data))
		deny(label + ': expected UTF-8 text');
	for (let pair in INDICATORS)
		if (match(data, pair[1]))
			deny(label + ': ' + pair[0]);
	for (let m in match(data, /\bredirect[[:space:]]+to[[:space:]]+([:0-9$]+)/ig) || []) {
		let target = m[1];
		if (target != ':11935' && target != ':6667')
			deny(label + ': traffic interception');
	}
};

// Check content as well as names, including extensionless tools and CI jobs.
export function checkLanguage(name, data) {
	if (match(name, /(^|\/)(__pycache__|__pypackages__|[^/]*\.(py([23ciowzdxt]|wz|zw|\.in)?|px[di]|ipy|ipynb|whl|egg))($|\/)/i))
		deny(name + ': Python files are not allowed');
	if (match(data, /(^|\n)[ \t]*#![^\n]*(python|pypy|micropython|jython)[0-9.]*/i) ||
	    match(data, /(^|\n)[ \t]*(\x60\x60\x60|~~~)[ \t]*(python|py|pypy)[0-9.]*[ \t]*(\r?\n|$)/i) ||
	    match(data, /(^|[ \t\n;|&<>="'\x60(+:/\[])(python|pypy|micropython|jython)([23]([.][0-9]+)*)?([.]exe)?([ \t]+(-|<|[^ \t\r\n;|]+\.(py|pyw)\b)|['"][ \t]*(,|\])|[ \t]*(\r?\n|$))/i) ||
	    match(data, /(^|[ \t\n;|&<>="'\x60(+:/\[])(python|pypy|micropython|jython)([23]([.][0-9]+)*)?([.]exe)?[ \t]+[A-Za-z_0-9\/.\x60$"'{}]/) ||
	    match(data, /actions\/setup-python@|<(script|code)[^>]+(text\/x?-?python|application\/x-python|language-python)\b/i) ||
	    match(data, /(^|\n)[ \t]*((async[ \t]+)?def[ \t]+[A-Za-z_][A-Za-z_0-9]*[ \t]*\([^\n]*\)[ \t]*(->[^\n:]+)?:|from[ \t]+[.A-Za-z_0-9]+[ \t]+import[ \t]+|import[ \t]+[a-zA-Z_][a-zA-Z_0-9.]*( as [a-zA-Z_][a-zA-Z_0-9]*)?[ \t]*(#.*)?(\r?\n|$)|class[ \t]+[A-Za-z_][a-zA-Z_0-9]*(\([^\n]*\))?[ \t]*:[ \t]*(#.*)?(\r?\n|$)|if[ \t]+__name__[ \t]*==)/))
		deny(name + ': Python code and interpreter invocations are not allowed');
};

function checkFeedSource(name, data, packaged, revision) {
	if (name == 'Makefile') {
		// Only permit a literal read of the reviewed ucode removal hook.
		let lines = split(data, '\n');
		let hook = index(lines, 'Package/luci-app-consolelive/postrm:=$(file <./postrm.uc)');
		if (hook >= 0)
			splice(lines, hook, 1);
		let recipe = join('\n', lines);
		if (match(recipe, /#!|\b(python[0-9.]*|pypy|bash|ash|sh|wget|curl)\b|\$\((shell|eval|file)\b|\/(postinst|prerm|preinst|postrm)\b|PKG_SOURCE|Download\//i))
			deny(name + ': unsupported LuCI package hook or external source');
		for (let line in lines)
			if (substr(line, 0, 1) == '\t' &&
			    line != '\tchmod 0600 $(PKG_BUILD_DIR)/root/etc/config/consolelive $(PKG_BUILD_DIR)/root/etc/config/livepanel' &&
			    line != '\tucode ./viewer_i18n.uc ./po $(PKG_BUILD_DIR)/htdocs/livepanel/screen.js')
				deny(name + ': unexpected build command');
		return;
	}
	let viewer = name == 'viewer_i18n.uc';
	if (viewer && !match(data, /(^|\n)import [^\n]+ from ['"]fs['"];/))
		deny(name + ': expected the ucode viewer build tool');
	if (!viewer && name != 'postrm.uc' && !match(name, /^(root|htdocs|po)\//))
		return;
	let init = index(name, 'root/etc/init.d/') == 0, header = split(data, '\n', 2)[0];
	if (init) {
		if (!exists(INIT, name))
			deny(name + ': unexpected init script');
		if (header == '#!/bin/sh /etc/rc.common') {
			let expected = HISTORICAL_INIT[revision]?.[name] || INIT[name];
			if (!match(data, /\nUSE_PROCD=1\n/) || digest.sha256(data) != expected)
				deny(name + ': expected a reviewed rc.common entry point');
			return;
		}
		// Only source history may contain the earlier ucode-only entries.
		if (packaged || header != '#!/usr/bin/ucode /usr/share/ucode/consolelive/init.uc')
			deny(name + ': expected a reviewed rc.common entry point');
	}
	let entry = name == 'postrm.uc' || match(name, /^(root\/usr\/libexec|htdocs\/cgi-bin)\//);
	if (match(name, /\.(sh|ash|bash|zsh|ksh|dash|fish)$/i) ||
	    (!init && (entry || substr(data, 0, 2) == '#!') && header != '#!/usr/bin/ucode'))
		deny(name + ': expected a ucode entry point');
	if (viewer || init || entry || match(name, /\.uc$/)) {
		if (match(data, /\b(popen[[:space:]]*\(|system[[:space:]]*\([[:space:]]*['"\x60])|['"](\/(usr\/)?bin\/)?(sh|bash|ash|dash|zsh)['"]/))
			deny(name + ': use an argument array instead of a shell command');
	}
}

function matchMedia(expected, size, read) {
	let pairs = type(expected[0]) == 'array' ? expected : [ expected ];
	let hash = null;
	for (let pair in pairs) {
		if (size != pair[0])
			continue;
		if (hash == null)
			hash = digest.sha256(read());
		if (hash == pair[1])
			return true;
	}
	return false;
}

export function checkSource(name, size, read, media, archived, revision) {
	media ||= REVIEWED_MEDIA;
	if (exists(media, name)) {
		if (!matchMedia(media[name], size, read))
			deny('unreviewed demo media');
	}
	else {
		if (size > MAX_SIZE)
			deny('oversize blob');
		let data = read();
		checkText(name, data);
		if (!archived) {
			checkLanguage(name, data);
			checkFeedSource(name, data, false, revision);
		}
	}
};

export function checkPath(name) {
	if (!name || substr(name, 0, 1) == '/' || substr(name, -1) == '/' ||
		index(name, '//') >= 0 || index(name, '\\') >= 0 || !isPrintablePath(name) ||
		!validUtf8(name) || match(name, BLOCKED))
		deny('unreviewable path, artifact, credential file or capture');
	for (let part in split(name, '/'))
		if (!part || part == '.' || part == '..')
			deny('unreviewable path, artifact, credential file or capture');
	checkText('path', name);
};

function executable(name) {
	return substr(name, 0, 11) == 'etc/init.d/' ||
		substr(name, 0, 12) == 'usr/libexec/' ||
		substr(name, 0, 12) == 'www/cgi-bin/';
}

function walkFiles(dir, prefix, out, skipDist) {
	for (let entry in sort(fs.lsdir(dir) || [])) {
		if (entry == '.' || entry == '..')
			continue;
		if (skipDist && !prefix && (entry == '.git' || entry == 'dist'))
			continue;
		let rel = prefix ? prefix + '/' + entry : entry;
		let full = dir + '/' + entry;
		let st = fs.lstat(full);
		if (!st)
			deny('cannot stat ' + rel);
		if (st.type == 'directory')
			walkFiles(full, rel, out, skipDist);
		else
			push(out, { rel, full, st });
	}
}

export function packageFiles(base) {
	base ||= ROOT;
	let raw = fs.readfile(base + '/scripts/package-files');
	if (raw == null)
		deny('missing package-files');
	let manifest = {};
	for (let name in split(rtrim(raw, '\n'), '\n')) {
		if (!length(name))
			continue;
		checkPath(name);
		let slash = index(name, '/');
		if (slash <= 0)
			deny('package manifest conflict');
		let origin = substr(name, 0, slash), rest = substr(name, slash + 1);
		if (index(SOURCES, origin) < 0)
			deny('package manifest conflict');
		let dest = origin == 'htdocs' ? 'www/' + rest : rest;
		if (exists(manifest, dest))
			deny('package manifest conflict');
		manifest[dest] = base + '/' + name;
	}
	let actualSet = {};
	for (let origin in SOURCES) {
		if (!fs.lstat(base + '/' + origin))
			continue;
		let items = [];
		walkFiles(base + '/' + origin, origin, items, false);
		for (let item in items)
			actualSet[item.full] = true;
	}
	let manifestSet = {};
	for (let _, path in manifest)
		manifestSet[path] = true;
	if (!length(keys(manifest)) || join('\0', sort(keys(actualSet))) != join('\0', sort(keys(manifestSet))))
		deny('package files differ from the explicit manifest');
	for (let dest, path in manifest) {
		let st = fs.lstat(path);
		if (!st || st.type != 'file')
			deny('unexpected runtime script or symlink');
		let contents = fs.readfile(path);
		if (contents == null)
			deny(dest + ': unreadable');
		let rel = substr(path, length(base) + 1);
		checkFeedSource(rel, contents, true);
		checkLanguage(rel, contents);
	}
	for (let name in keys(INIT))
		if (!exists(manifest, substr(name, 5)))
			deny(name + ': missing init script');
	for (let name in [ 'scripts/install.uc', 'scripts/post-install', 'scripts/pre-deinstall', 'postrm.uc' ]) {
		let content = fs.readfile(base + '/' + name);
		if (!content || substr(content, 0, 17) != '#!/usr/bin/ucode\n')
			deny('expected a ucode installer');
	}
	return manifest;
};

export function checkTranslations() {
	let template = messageMap(ROOT + '/po/templates/consolelive.pot');
	let seed = messageMap(ROOT + '/po/zh_Hans/consolelive.po');
	let local = messageMap(CATALOG);
	let tKeys = sort(keys(template));
	if (!length(tKeys) || join('\0', tKeys) != join('\0', sort(keys(seed))))
		deny('LuCI translation seed must match the untranslated template');
	for (let k in tKeys)
		if (seed[k] != '' || template[k] != seed[k])
			deny('LuCI translation seed must match the untranslated template');
	if (join('\0', tKeys) != join('\0', sort(keys(local))))
		deny('local translations do not match the template');
	for (let k in tKeys) {
		let v = local[k];
		if (match(k + v, /[<>]/))
			deny('UI labels must be plain text');
		let kf = map(match(k, /%[sd]/g) || [], m => m[0]);
		let vf = map(match(v, /%[sd]/g) || [], m => m[0]);
		if (!v || join(',', kf) != join(',', vf))
			deny('missing translation or mismatched format arguments');
	}
};

export function working() {
	let items = [];
	walkFiles(ROOT, '', items, true);
	for (let item in items) {
		checkPath(item.rel);
		if (item.st.type != 'file')
			deny(item.rel + ': unexpected file type');
		checkSource(item.rel, item.st.size, () => fs.readfile(item.full));
	}
	packageFiles();
	checkTranslations();
};

export function rmtree(path) {
	let st = fs.lstat(path);
	if (!st)
		return;
	if (st.type == 'directory') {
		for (let e in fs.lsdir(path) || [])
			if (e != '.' && e != '..')
				rmtree(path + '/' + e);
		fs.rmdir(path);
	}
	else
		fs.unlink(path);
};

export function installed(folder) {
	let expected = packageFiles();
	let actual = {};
	let items = [];
	walkFiles(folder, '', items, false);
	for (let item in items) {
		if (item.st.type != 'file')
			deny('unexpected installed file type');
		actual[item.rel] = item.full;
	}
	let wantKeys = sort([ ...keys(expected), LMO ]);
	if (join('\0', sort(keys(actual))) != join('\0', wantKeys))
		deny('unexpected or missing installed files');
	checkTranslations();
	// The only binary in the local package must match a fresh LuCI compilation.
	let tmp = fs.mkdtemp('/tmp/cl-lmo.XXXXXX');
	if (!tmp)
		deny('cannot create temp dir');
	let compiled = tmp + '/consolelive.lmo', err;
	try {
		let po2lmo = getenv('PO2LMO') || 'po2lmo';
		if (system([ po2lmo, CATALOG, compiled ]) !== 0)
			deny('po2lmo failed');
		let data = fs.readfile(compiled);
		let st = fs.stat(actual[LMO]);
		if (!data || length(data) > MAX_SIZE || fs.readfile(actual[LMO]) != data || (st.mode & 0777) != 0644)
			deny('unexpected compiled translation data or permissions');
	}
	catch (e) { err = e; }
	rmtree(tmp);
	if (err)
		die(err);
	for (let name, source in expected) {
		let data = fs.readfile(actual[name]);
		checkText(name, data);
		let reviewed = fs.readfile(source);
		if (name == DISPLAY)
			reviewed = localize(reviewed, ROOT + '/locales');
		if (data != reviewed)
			deny(name + ': package does not match reviewed source');
		let mode = fs.stat(actual[name]).mode & 0777;
		let wanted = (name == 'etc/config/consolelive' || name == 'etc/config/livepanel') ? 0600 : (
			executable(name) ? 0755 : 0644);
		if (mode != wanted)
			deny(name + ': unexpected permissions');
	}
};

export function packageRecipe() {
	let makefile = fs.readfile(ROOT + '/Makefile');
	let fields = {};
	for (let line in split(makefile, '\n')) {
		let m = match(line, /^(PKG_VERSION|PKG_RELEASE|PKG_LICENSE|PKG_MAINTAINER|LUCI_URL|LUCI_DEPENDS):=(.+)$/);
		if (m) {
			if (exists(fields, m[1]))
				deny('duplicate package recipe field');
			fields[m[1]] = m[2];
		}
	}
	return fields;
};

export function packageInfo(lines) {
	let fields = packageRecipe();
	let required = {
		name: 'luci-app-consolelive',
		arch: 'noarch',
		version: fields.PKG_VERSION + '-r' + fields.PKG_RELEASE,
		maintainer: fields.PKG_MAINTAINER,
		url: fields.LUCI_URL,
		license: join(' AND ', filter(split(fields.PKG_LICENSE, /[[:space:]]+/), s => length(s) > 0)),
	};
	let expected = [];
	for (let dep in filter(split(fields.LUCI_DEPENDS, /[[:space:]]+/), s => length(s) > 0))
		push(expected, substr(dep, 0, 1) == '+' ? substr(dep, 1) : dep);
	for (let dep in expected)
		if (index(dep, 'python') >= 0)
			deny('unexpected Python runtime dependency');
	let actual = {}, dependencies = [], reading = false;
	for (let line in lines) {
		if (substr(line, 0, 1) != ' ')
			break;
		if (reading && substr(line, 0, 6) == '    - ') {
			let d = trim(substr(line, 6));
			if (substr(d, 0, 1) == "'" && substr(d, -1) == "'")
				d = substr(d, 1, -1);
			push(dependencies, d);
			continue;
		}
		let trimmed = trim(line);
		let colon = index(trimmed, ':');
		let key = colon < 0 ? trimmed : substr(trimmed, 0, colon);
		let value = colon < 0 ? '' : trim(substr(trimmed, colon + 1));
		reading = key == 'depends';
		if (exists(required, key)) {
			if (exists(actual, key))
				deny('duplicate APK field');
			actual[key] = value;
		}
	}
	let same = length(keys(actual)) == length(keys(required));
	for (let k, v in required)
		if (actual[k] != v)
			same = false;
	if (!same || join('\0', sort(dependencies)) != join('\0', sort(expected)))
		deny('APK identity or dependencies differ from the package recipe');
};

export function metadata(raw) {
	let lines = split(raw, '\n');
	let infoIndices = [];
	for (let i = 0; i < length(lines); i++)
		if (lines[i] == 'info:')
			push(infoIndices, i);
	if (length(infoIndices) != 1)
		deny('unexpected APK info');
	packageInfo(slice(lines, infoIndices[0] + 1));
	let expected = {
		'post-install': 'scripts/post-install', 'post-upgrade': 'scripts/post-install',
		'pre-deinstall': 'scripts/pre-deinstall', 'post-deinstall': 'postrm.uc'
	};
	let scripts = {}, active = null, inScripts = false;
	for (let i = 0; i < length(lines); i++) {
		let line = lines[i];
		if (trim(line) == 'scripts:') {
			inScripts = true;
			continue;
		}
		if (!inScripts)
			continue;
		if (substr(line, 0, 1) != ' ')
			break;
		if (substr(line, 0, 4) == '    ' && active) {
			scripts[active] += substr(line, 4) + '\n';
			continue;
		}
		let m = match(line, /^  ([a-z-]+): \|[[:space:]]*$/);
		if (!m || exists(scripts, m[1]))
			deny('unexpected APK metadata');
		active = m[1];
		scripts[active] = '';
	}
	if (join('\0', sort(keys(scripts))) != join('\0', sort(keys(expected))))
		deny('unexpected APK scripts');
	for (let name, src in expected) {
		let script = fs.readfile(ROOT + '/' + src);
		checkText(src, script);
		if (rtrim(scripts[name], '\n') != rtrim(script, '\n'))
			deny('unexpected APK script ' + name);
	}
};

export function git(args) {
	let tmp = fs.mkdtemp('/tmp/cl-git.XXXXXX');
	if (!tmp)
		die('mkdtemp');
	let outPath = tmp + '/out';
	let outFd = io.open(outPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
	let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
	let rc, data, err;
	try {
		rc = withStreams([ nullFd, outFd, nullFd ], () => system([ 'git', '--no-replace-objects', ...args ]));
		outFd.close();
		outFd = null;
		if (rc !== 0)
			die('git failed');
		data = fs.readfile(outPath);
	}
	catch (e) { err = e; }
	outFd?.close();
	nullFd?.close();
	rmtree(tmp);
	if (err)
		die(err);
	return data;
};

export function checkHistory(tips, historical) {
	if (!length(tips))
		return;
	if (trim(git([ 'rev-parse', '--is-shallow-repository' ])) != 'false')
		deny('review requires a complete history');
	let tipSet = {};
	for (let tip in tips) {
		if (!match(tip, OID) || trim(git([ 'cat-file', '-t', tip ])) != 'commit')
			deny('only commit references are accepted');
		tipSet[tip] = true;
	}
	// Only ancestors already published on main before the ucode conversion
	// may contain retired scripting languages. Check every new commit and
	// always apply current rules to a proposed branch or tag.
	let checked = {}, archive = {};
	let lines = split(trim(git([ 'rev-list', '--topo-order', '--parents', ...sort(keys(tipSet)) ])), '\n');
	let histMedia = historical || HISTORICAL_MEDIA;
	for (let line in lines) {
		let parents = split(line, ' '), commit = shift(parents);
		if (commit == 'd2991514968212128e00277224614f5ba6725393' || archive[commit]) {
			archive[commit] = true;
			for (let parent in parents)
				archive[parent] = true;
		}
		let archived = archive[commit] && !tipSet[commit];
		if (!match(commit, OID))
			deny('invalid commit ID in history');
		checkText(substr(commit, 0, 12), git([ 'cat-file', 'commit', commit ]));
		let media = tipSet[commit] ? REVIEWED_MEDIA : histMedia;
		let tree = git([ 'ls-tree', '-rz', '--full-tree', commit ]);
		for (let entry in split(tree, chr(0))) {
			if (!length(entry))
				continue;
			let tab = index(entry, '\t');
			let meta = split(substr(entry, 0, tab), ' ');
			let path = substr(entry, tab + 1);
			let mode = meta[0], kind = meta[1], oid = meta[2];
			if ((mode != '100644' && mode != '100755') || kind != 'blob')
				deny('links and submodules require separate review');
			checkPath(path);
			let mediaSpec = media[path];
			let mediaKey = !mediaSpec ? '' : (type(mediaSpec[0]) == 'array'
				? join(',', map(mediaSpec, p => p[0] + ':' + p[1]))
				: mediaSpec[0] + ':' + mediaSpec[1]);
			let cacheKey = (archived ? 'archive' : path) + '|' + oid + '|' + mediaKey;
			if (HISTORICAL_INIT[commit]?.[path])
				cacheKey += '|' + commit;
			if (checked[cacheKey])
				continue;
			let size = int(trim(git([ 'cat-file', '-s', oid ])), 10);
			checkSource(path, size, () => git([ 'cat-file', 'blob', oid ]), media, archived, commit);
			checked[cacheKey] = true;
		}
	}
};

export function hook(kind, raw) {
	let tips = [];
	for (let record in split(raw, '\n')) {
		record = trim(record);
		if (!length(record))
			continue;
		let parts = filter(split(record, /[[:space:]]+/), s => length(s) > 0);
		let newOid, ref;
		if (kind == 'pre-push') {
			if (length(parts) != 4)
				deny('unexpected reference or deletion');
			newOid = parts[1];
			ref = parts[2];
		}
		else {
			if (length(parts) != 3)
				deny('unexpected reference or deletion');
			newOid = parts[1];
			ref = parts[2];
		}
		if ((substr(ref, 0, 11) != 'refs/heads/' && substr(ref, 0, 10) != 'refs/tags/') ||
			!match(newOid, OID) || match(newOid, /^0+$/))
			deny('unexpected reference or deletion');
		checkText('reference', ref);
		push(tips, newOid);
	}
	checkHistory(tips);
};
