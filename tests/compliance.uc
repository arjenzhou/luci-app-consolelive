#!/usr/bin/ucode
// Only temporary local repositories. No GitHub login, remote service or deployment.
import * as fs from 'fs';
import * as compliance from '../scripts/compliance_lib.uc';
import { ROOT, withTemp, mkdirs, runCmd, evaluate, assertEq, assertRaises, suite } from './ucode/harness.uc';

let t = suite('compliance');

function checkNetwork(args) {
	return evaluate('ingest', 'ingest.localNetwork(...input)', args);
}

t.test('test_signed_metadata_dependencies_match_feed_and_have_no_python', () => {
	let recipe = {};
	for (let line in split(fs.readfile(ROOT + '/Makefile'), '\n')) {
		let m = match(line, /^((PKG_|LUCI_)[A-Z_]+):=(.+)$/);
		if (m)
			recipe[m[1]] = m[3];
	}
	let deps = map(filter(split(recipe.LUCI_DEPENDS, /[[:space:]]+/), s => length(s) > 0),
		d => substr(d, 0, 1) == '+' ? substr(d, 1) : d);
	let info = [
		'  name: luci-app-consolelive',
		'  arch: noarch',
		sprintf('  version: %s-r%s', recipe.PKG_VERSION, recipe.PKG_RELEASE),
		'  maintainer: arjenzhou <github@arjenzhou.com>',
		'  url: https://arjenzhou.com/consolelive/',
		'  license: Apache-2.0 AND Unicode-DFS-2016',
		'  depends:'
	];
	let records = [ ...info, ...map(deps, d => '    - ' + d) ];
	compliance.packageInfo(records);
	for (let invalid in [
		slice(records, 0, -1),
		[ ...records, '    - py' + 'thon3' ],
		[ ...records, '    - ucode' ],
		slice(records, 1),
		filter(records, line => !match(line, /^  maintainer:/)),
		map(records, line => match(line, /^  url:/) ? '  url: https://example.org/' : line),
		[ ...records, '  arch: x86_64' ]
	])
		assertRaises(() => compliance.packageInfo(invalid), 'DENIED:');
});

t.test('test_reviewed_media_are_bound_to_path_and_content', () => {
	let pkg = compliance.packageFiles();
	let pkgValues = {};
	for (let _, v in pkg)
		pkgValues[v] = true;
	for (let name, _ in compliance.REVIEWED_MEDIA) {
		let path = ROOT + '/' + name;
		let size = fs.stat(path).size;
		compliance.checkSource(name, size, () => fs.readfile(path));
		let zeros = chr(0);
		while (length(zeros) < size)
			zeros += zeros;
		zeros = substr(zeros, 0, size);
		assertRaises(() => compliance.checkSource(name, size, () => zeros), 'unreviewed demo');
		assertRaises(() => compliance.checkSource('other.mp4', size, () => fs.readfile(path)),
			size > 1024 * 1024 ? 'oversize' : 'binary');
		assert(!pkgValues[path], name + ' must not be in package');
	}
});

t.test('test_local_hosts_only', () => {
	checkNetwork([ '192.168.10.1', '192.168.10.1/24', '192.168.10.2', '192.168.10.3' ]);
	for (let source in [ '', '192.168.10.0', '192.168.10.1', '192.168.10.255', '10.0.0.1',
		'203.0.113.24', '192.168.10.2\n', '127.0.0.1', '::1' ])
		assertRaises(() => checkNetwork([ '192.168.10.1', '192.168.10.0/24', source ]));
	for (let peer in [ '192.168.10.1', '192.168.0.2', '203.0.113.7' ])
		assertRaises(() => checkNetwork([ '192.168.10.1', '192.168.10.0/24', '192.168.10.2', peer ]));
	assertRaises(() => checkNetwork([ '203.0.113.1', '203.0.113.0/24', '203.0.113.2' ]));
});

t.test('test_regression_signatures', () => {
	for (let marker in [ 'official permission', 'local text' ])
		compliance.checkText('example', marker);
	for (let marker in [
		'dnat' + ' to :' + '1', 'redirect' + ' to :' + '1935', 'nf_' + 'queue',
		'webcast' + 'ChatMessage', 'helix/chat/' + 'messages',
		'api.live.' + 'bilibili.com/room/v1/Room/startLive',
		'passport.' + 'bilibili.com/x/passport-login/web/qrcode/generate',
		'live.' + 'douyin.com/webcast/room/create',
		'DYLive' + 'Broadcast',
		'/' + 'srv/projects/example',
		'/' + 'home/dev/work',
		'SESS' + 'DATA=' + 'XXXXXXXXXXXX',
		'-----BEGIN ' + 'PRIVATE KEY-----', chr(0)
	])
		assertRaises(() => compliance.checkText('example', marker), 'DENIED:');
});

t.test('test_no_unlisted_files_in_installation', () => {
	withTemp(tmp => {
		fs.writefile(tmp + '/extra', 'unexpected');
		assertRaises(() => compliance.installed(tmp), 'DENIED:');
	});
});

t.test('test_reject_non_ucode_entry_and_shell_command_strings', () => {
	withTemp(base => {
		mkdirs(base + '/scripts');
		mkdirs(base + '/root/usr/libexec');
		fs.writefile(base + '/scripts/package-files', 'root/usr/libexec/consolelive\n');
		for (let content in [ '#!/bin/sh\n', '#!/usr/bin/py' + 'thon3\n', "#!/usr/bin/ucode\nsystem('echo');",
			'#!/usr/bin/ucode\nfs.popen(cmd);' ]) {
			fs.writefile(base + '/root/usr/libexec/consolelive', content);
			assertRaises(() => compliance.packageFiles(base), /ucode entry|argument array/);
		}
	});
});

t.test('test_shell_is_limited_to_the_two_reviewed_rc_common_entries', () => {
	let check = (name, data) => compliance.checkSource(name, length(data), () => data);
	for (let name in [ 'consolelive', 'livepanel' ]) {
		let path = 'root/etc/init.d/' + name, entry = fs.readfile(ROOT + '/' + path);
		check(path, entry);
		assertEq(split(entry, '\n')[0], '#!/bin/sh /etc/rc.common');
		assert(match(entry, /\nUSE_PROCD=1\n/));
		for (let changed in [ replace(entry, ' /etc/rc.common', ''), replace(entry, 'USE_PROCD=1', 'USE_PROCD=0'),
			replace(entry, 'START=', 'STOP='), entry + 'echo unexpected\n' ])
			assertRaises(() => check(path, changed), 'DENIED:');
		for (let other in [ 'root/etc/init.d/extra', 'root/usr/libexec/' + name, 'root/etc/uci-defaults/90-extra',
			'root/usr/share/ucode/consolelive/extra.uc', 'htdocs/cgi-bin/' + name, 'postrm.uc' ])
			assertRaises(() => check(other, entry), 'DENIED:');
	}
});

t.test('test_inactive_default_and_explicit_listener', () => {
	let base = ROOT + '/root';
	let def = fs.readfile(base + '/etc/config/consolelive');
	for (let name in [ 'enabled', 'approved', 'ps5_redirect', 'bili_chat', 'ps5_chat' ])
		assert(index(def, "option " + name + " '0'") >= 0);
	let script = fs.readfile(base + '/usr/libexec/consolelive');
	let rules = fs.readfile(base + '/usr/share/ucode/consolelive/ingest.uc');
	assert(index(def, "option http_scope 'subnet'") < 0);
	assert(index(rules, "main.http_scope ?? 'device'") >= 0);
	assert(index(rules, "main.http_limit ?? '8'") >= 0);
	assert(index(rules, 'enabled(main.ps5_redirect)') >= 0);
	assert(index(rules, 'enabled(main.ps5_chat)') >= 0);
	assert(index(rules, 'ct status != dnat') >= 0);
	assert(index(rules, 'ip saddr ${viewers} ct status != dnat accept') >= 0);
	for (let port in [ '11935', '18080', '@ps5_chat_ports' ])
		assert(index(rules, 'ip daddr ${router} tcp dport ' + port + ' drop') >= 0);
	assert(index(rules, 'set ps5_chat_ports { type inet_service;') >= 0);
	assert(index(rules, 'elements = { 6667 }') >= 0);
	assert(index(rules, 'chain redirect_ps5') >= 0);
	assert(index(rules, 'chain block_forward') >= 0);
	assert(index(rules, '${source} tcp dport 1935 redirect to :11935') >= 0);
	assert(index(rules, '${source} tcp dport @ps5_chat_ports redirect to :6667') >= 0);
	assert(index(rules, '${source} tcp dport 1935 reject with tcp reset') >= 0);
	assert(index(rules, '${source} tcp dport @ps5_chat_ports reject with tcp reset') >= 0);
	let init = fs.readfile(base + '/usr/share/ucode/consolelive/init.uc');
	assert(index(init, 'syncChat(enabled(main.ps5_chat))') >= 0);
	assert(index(rules, 'flush set ip consolelive ps5_chat_ports') >= 0);
	assert(index(rules, 'add element ip consolelive ps5_chat_ports { 6667 }') >= 0);
	// No .py or .sh under root/
	let checkWalk;
	checkWalk = function(dir) {
		for (let e in fs.lsdir(dir) || []) {
			if (e == '.' || e == '..') continue;
			let full = dir + '/' + e;
			let st = fs.lstat(full);
			if (st.type == 'directory') checkWalk(full);
			else assert(!match(e, /\.(py|sh)$/), 'unexpected script in root/: ' + full);
		}
	};
	checkWalk(base);
	assert(index(rules, 'type nat hook prerouting') >= 0);
	assert(index(script, 'config = load();') < index(script, 'installRules(config);'));
	assert(index(rules, '!enabled(main.approved) || !main.publisher || !enabled(main.enabled)') >= 0);
});

t.test('test_luci_hook_allowed_once_on_a_complete_line', () => {
	let hook = 'Package/luci-app-consolelive/postrm:=$(file <./postrm.uc)';
	let check = data => compliance.checkSource('Makefile', length(data), () => data);
	check('PKG_RELEASE:=1\n' + hook + '\ninclude ../../luci.mk\n');
	for (let data in [ hook + '\n' + hook, 'other ' + hook, hook + ' more', hook + '\n$(shell echo test)' ])
		assertRaises(() => check(data), 'DENIED:');
});

t.test('test_language_policy_checks_paths_interpreters_and_inline_invocations', () => {
	let forbidden = 'py' + 'thon3';
	for (let file in [ 'tool.PY', 'test.pyw', 'pkg.pyi', 'app.pyz', 'out.pyc', 'example.ipynb', '__pycache__/entry',
		'tool.py3', 'generated.py.in', 'app.pyzw', 'tools/tmp.pxi', 'notebook.ipy' ])
		assertRaises(() => compliance.checkLanguage(file, ''), 'DENIED:');
	for (let raw in [ '#!/usr/bin/env -S ' + forbidden + ' -I\n', '#!/usr/bin/' + forbidden + '\n',
		'run: ' + forbidden + ' -c', 'shell: ' + forbidden, '["' + forbidden + '", "-m"]',
		'run: ' + forbidden + ' ./no-extension', 'uses: actions/setup-' + 'py' + 'thon@v6',
		'<script type="text/' + 'py' + 'thon"></script>', '    ' + forbidden + ' <<EOF\nEOF', '~~~' + forbidden + '\n~~~' ])
		assertRaises(() => compliance.checkLanguage('tool', raw), 'DENIED:', raw);
	for (let pair in [ [ 'viewer_i18n.uc', '#!/bin/sh\n' ], [ 'Makefile', 'define Package/example/postinst\n' ],
		[ 'Makefile', '\techo test\n' ], [ 'Makefile', 'PKG_SOURCE_URL:=example.invalid' ],
		[ 'Makefile', 'Package/luci-app-consolelive/postrm:=$(file <./unknown)' ],
		[ 'postrm.uc', '#!/bin/sh\n' ], [ 'postrm.uc', '#!/usr/bin/ucode\nsystem("date");\n' ],
		[ 'root/tool.bash', '' ], [ 'htdocs/cgi-bin/test', '#!/bin/ash\n' ],
		[ 'root/tool.uc', "system([ '/bin/sh', '-c', value ]);" ] ])
		assertRaises(() => compliance.checkSource(pair[0], length(pair[1]), () => pair[1]), 'DENIED:');
});

function withGitRepo(fn) {
	withTemp(tmp => {
		let client = tmp + '/client', server = tmp + '/remote.git';
		fs.mkdir(client);
		let env = { PATH: getenv('PATH'), HOME: tmp, GIT_CONFIG_NOSYSTEM: '1',
			GIT_ALLOW_PROTOCOL: 'file', LC_ALL: 'C' };
		function runGit(args, fail) {
			let res = runCmd([ 'git', ...args ], { env, clearEnv: true, cwd: client });
			if (fail) {
				assert(res.rc !== 0, 'expected git failure: ' + res.stdout);
				assert(index(res.stderr, 'ConsoleLive rejected') >= 0, res.stderr);
			}
			else
				assert(res.rc === 0, res.stderr);
			return trim(res.stdout);
		}
		function record(text, name, message) {
			fs.writefile(client + '/' + (name || 'file.md'), text);
			runGit([ 'add', '--all' ]);
			runGit([ 'commit', '-qm', message || 'test' ]);
			return runGit([ 'rev-parse', 'HEAD' ]);
		}
		function historyScan(repo) {
			return runCmd([ 'ucode', '-S', ROOT + '/scripts/compliance.uc', '--history' ],
				{ env, clearEnv: true, cwd: repo || client });
		}
		runGit([ 'init', '-q', '-b', 'main' ]);
		runGit([ 'config', 'user.name', 'Offline review' ]);
		runGit([ 'config', 'user.email', 'review@example.invalid' ]);
		runGit([ 'init', '-q', '--bare', '-b', 'main', server ]);
		runGit([ '--git-dir', server, 'config', 'core.hooksPath', ROOT + '/.githooks' ]);
		runGit([ 'remote', 'add', 'test', server ]);
		fn({ tmp, client, server, env, runGit, record, historyScan });
	});
}

t.test('test_clean_history_needs_no_approval_files', () => {
	withGitRepo(g => {
		let first = g.record('first version');
		g.runGit([ 'push', 'test', 'main' ]);
		assertEq(g.runGit([ '--git-dir', g.server, 'rev-parse', 'main' ]), first);
		for (let repo in [ g.client + '/.git', g.server ])
			assert(!fs.lstat(repo + '/consolelive-reviewed'));
		fs.writefile(g.client + '/.git/consolelive-reviewed', first + '\n');
		let second = g.record('changed');
		let scan = g.historyScan();
		assert(scan.rc === 0, scan.stderr);
		g.runGit([ 'push', 'test', 'main' ]);
		assertEq(g.runGit([ '--git-dir', g.server, 'rev-parse', 'main' ]), second);
		assertEq(fs.readfile(g.client + '/.git/consolelive-reviewed'), first + '\n');
	});
});

t.test('test_current_and_intermediate_language_violations_rejected_on_both_sides', () => {
	withGitRepo(g => {
		g.record('inert');
		let bad = g.record('inert', 'renamed.PY');
		assert(g.historyScan().rc !== 0);
		let ref = 'refs/heads/main';
		let zero = replace(sprintf('%40s', ''), / /g, '0');
		let result = runCmd([ 'ucode', '-S', ROOT + '/scripts/compliance.uc', '--hook', 'pre-push' ],
			{ env: g.env, clearEnv: true, cwd: g.client, input: join(' ', [ ref, bad, ref, zero ]) + '\n' });
		assert(result.rc !== 0 && index(result.stderr, 'Python files') >= 0);
		g.runGit([ 'push', 'test', 'main' ], true);
		fs.unlink(g.client + '/renamed.PY');
		g.record('fixed');
		assert(g.historyScan().rc !== 0);
		g.runGit([ 'push', 'test', 'main' ], true);
	});
});

t.test('test_shallow_history_is_rejected', () => {
	withGitRepo(g => {
		g.record('first');
		g.record('second');
		let clone = g.tmp + '/shallow';
		g.runGit([ 'clone', '-q', '--depth=1', 'file://' + g.client, clone ]);
		let res = g.historyScan(clone);
		assert(res.rc !== 0);
		assert(index(res.stderr, 'complete history') >= 0, res.stderr);
	});
});

t.test('test_reviewed_preview_cannot_be_reused_under_another_path', () => {
	withGitRepo(g => {
		let p = g.client + '/docs/media/ConsoleLive-preview.webp';
		mkdirs(fs.dirname(p));
		let previewBytes = fs.readfile(ROOT + '/docs/media/ConsoleLive-preview.webp');
		fs.writefile(p, previewBytes);
		g.record('demo');
		assert(g.historyScan().rc === 0);
		fs.writefile(g.client + '/other.webp', previewBytes);
		g.record('copied');
		g.runGit([ 'push', 'test', 'main' ], true);
	});
});

t.test('test_retired_media_is_only_accepted_in_ancestors', () => {
	withGitRepo(g => {
		let name = 'docs/media/ConsoleLive-demo.mp4';
		let p = g.client + '/' + name;
		mkdirs(fs.dirname(p));
		fs.writefile(p, fs.readfile(ROOT + '/docs/media/ConsoleLive-preview.webp'));
		let old = g.record('old demo');
		fs.unlink(p);
		let current = g.record('retired demo');
		let preview = compliance.REVIEWED_MEDIA['docs/media/ConsoleLive-preview.webp'];
		let hist = { ...compliance.HISTORICAL_MEDIA };
		hist[name] = preview;
		let prev = fs.getcwd();
		let err;
		try {
			fs.chdir(g.client);
			compliance.checkHistory([ current ], hist);
			assertRaises(() => compliance.checkHistory([ old, current ], hist), 'DENIED:');
		}
		catch (e) { err = e; }
		fs.chdir(prev);
		if (err)
			die(err);
	});
});

t.test('test_intermediate_unsafe_commit_even_when_tip_is_clean', () => {
	withGitRepo(g => {
		g.record('webcast' + 'ChatMessage');
		g.record('fixed');
		let scan = g.historyScan();
		assert(scan.rc !== 0);
		assert(index(scan.stderr, 'non-public collection') >= 0, scan.stderr);
		g.runGit([ 'push', 'test', 'HEAD:refs/heads/next' ], true);
		g.runGit([ 'push', 'test', 'HEAD:refs/tags/example' ], true);
		assertEq(g.runGit([ '--git-dir', g.server, 'for-each-ref' ]), '');
	});
});

t.test('test_rejected_blob_and_message', () => {
	withGitRepo(g => {
		g.record('fake', 'data.apk');
		g.runGit([ 'push', 'test', 'main' ], true);
		g.runGit([ 'rm', '-q', 'data.apk' ]);
		fs.writefile(g.client + '/file.md', 'clean');
		g.runGit([ 'add', 'file.md' ]);
		g.runGit([ 'commit', '-q', '--amend', '-m', 'user:write:' + 'chat' ]);
		g.runGit([ 'push', 'test', 'main' ], true);
	});
});

t.test('test_mixed_push_checks_every_ref', () => {
	withGitRepo(g => {
		g.record('clean');
		g.runGit([ 'switch', '-qc', 'other' ]);
		g.record('binary' + chr(0) + 'payload');
		g.runGit([ 'switch', '-q', 'main' ]);
		g.runGit([ 'push', 'test', 'main', 'other' ], true);
		assertEq(g.runGit([ '--git-dir', g.server, 'for-each-ref' ]), '');
	});
});

t.test('test_symlink_rejected_on_client_and_server', () => {
	withGitRepo(g => {
		g.record('clean');
		fs.symlink('file.md', g.client + '/link');
		g.runGit([ 'add', 'link' ]);
		g.runGit([ 'commit', '-qm', 'link' ]);
		assert(g.historyScan().rc !== 0);
		g.runGit([ 'push', 'test', 'main' ], true);
	});
});

t.test('test_noncommit_tag_and_unexpected_reference', () => {
	withGitRepo(g => {
		g.record('clean');
		g.runGit([ 'tag', '-a', 'annotated', '-m', 'tag message' ]);
		g.runGit([ 'push', 'test', 'refs/tags/annotated' ], true);
		g.runGit([ 'push', 'test', 'HEAD:refs/other/test' ], true);
	});
});

t.done();
