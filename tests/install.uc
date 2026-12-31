#!/usr/bin/ucode
// Run the package lifecycle and status reads with mock UCI, nft and init services.
import * as fs from 'fs';
import * as digest from 'digest';
import { ROOT, withTemp, mkdirs, runCmd, Runtime, evaluate, exercise, assertEq, suite } from './ucode/harness.uc';

const INSTALL = ROOT + '/scripts/install.uc';
const PID = fs.readlink('/proc/self');

let t = suite('install');

function withLifecycle(fn) {
	let rt = Runtime();
	let err;
	try {
		fs.mkdir(rt.media);
		let panel = rt.base + '/livepanel';
		fs.writefile(panel, "config panel 'main'\n option size '40'\n");
		rt.tool('nft', 'echo "$@" >> "$0.calls"');
		let calls = rt.base + '/init.calls';
		function execute(action, env, args) {
			rt.invoke(action == 'postrm.uc' ? action : 'scripts/' + (action || 'post-install'), args, '', env);
		}
		fn({ rt, work: rt.media, panel, calls, execute });
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
}

// Run the target's rc.common and procd.sh with their own JSON encoder. Only
// the bus, configuration and runtime paths are isolated by the test harness.
function withInit(fn) {
	withLifecycle(m => {
		let rt = m.rt, image = rt.base + '/image';
		let root = getenv('OPENWRT_ROOTFS') || fs.dirname(fs.dirname(fs.readlink('/proc/self/exe')));
		let loader = root + '/lib/ld-musl-x86_64.so.1';
		assert(fs.access(loader), 'set OPENWRT_ROOTFS to the OpenWrt x86-64 test rootfs');
		for (let path in [ '/etc/rc.common', '/lib/functions.sh', '/lib/functions/service.sh',
			'/lib/functions/procd.sh', '/usr/share/libubox/jshn.sh' ]) {
			mkdirs(fs.dirname(image + path));
			let source = fs.readfile(root + path);
			assert(source, 'missing OpenWrt test file ' + path);
			fs.writefile(image + path, source);
		}
		for (let dir in [ '/etc/init.d', '/etc/rc.d', '/var/lock' ])
			mkdirs(image + dir);
		let helper = rt.modules + '/consolelive/init.uc';
		let source = fs.readfile(helper);
		assert(index(source, "from 'ubus';") >= 0);
		fs.writefile(helper, replace(source, "from 'ubus';", "from 'initbus';"));
		fs.writefile(rt.modules + '/initbus.uc', fs.readfile(ROOT + '/tests/ucode/initbus.uc'));
		for (let name in [ 'consolelive', 'livepanel' ]) {
			let path = '/etc/init.d/' + name;
			let entry = fs.readfile(ROOT + '/root' + path);
			fs.writefile(image + path, replace(entry, '/usr/bin/ucode /usr/share/ucode/consolelive/init.uc',
				'ucode -L "$MODULES" "$MODULES/consolelive/init.uc"'));
			fs.chmod(image + path, 0755);
		}
		rt.tool('jshn', 'exec "$LOADER" --library-path "$LIBS" "$ROOTFS/usr/bin/jshn" "$@"');
		rt.tool('ubus', `exec ucode -S -L "$MODULES" -e 'import { connect } from "initbus";
			connect().call(ARGV[1], ARGV[2], json(ARGV[3]));' "$@"`);
		let env = { PATH: rt.base + ':' + getenv('PATH'), IPKG_INSTROOT: image, MODULES: rt.modules,
			LOADER: loader, LIBS: root + '/lib:' + root + '/usr/lib', ROOTFS: root };
		function run(name, op, extra, fail) {
			let rc = [ image + '/etc/rc.common', image + '/etc/init.d/' + name, op ];
			let shell = [ loader, '--library-path', env.LIBS, root + '/bin/busybox', 'ash' ];
			let result = runCmd([ 'timeout', '6', ...shell, ...rc ],
				{ env: { ...env, ...(extra || {}) }, clearEnv: true });
			assertEq(result.rc, fail ? 1 : 0, name + ' ' + op + ': ' + result.stderr);
		}
		let state = name => json(fs.readfile(image + '/' + name + '.json') || 'null');
		let actions = () => fs.readfile(image + '/actions') || '';
		fn({ ...m, image, run, state, actions });
	});
}

t.test('test_init_links_follow_packaged_start_and_stop_order', () => {
	withInit(m => {
		for (let name, order in { consolelive: [ 'S95', 'K10' ], livepanel: [ 'S97', 'K08' ] }) {
			m.run(name, 'enabled', {}, true);
			m.run(name, 'enable');
			m.run(name, 'enabled');
			for (let prefix in order)
				assertEq(fs.realpath(m.image + '/etc/rc.d/' + prefix + name), m.image + '/etc/init.d/' + name);
			m.run(name, 'disable');
			m.run(name, 'enabled', {}, true);
			for (let prefix in order)
				assert(!fs.lstat(m.image + '/etc/rc.d/' + prefix + name));
		}
		assertEq(m.actions(), '');
		assert(!fs.lstat(m.rt.base + '/nft.calls'));
	});
});

t.test('test_rc_common_registers_only_selected_instances_and_triggers', () => {
	withInit(m => {
		for (let name in [ 'consolelive', 'livepanel' ]) {
			m.run(name, 'boot');
			let service = m.state(name);
			assertEq(service.instances, {});
			assertEq(service.triggers[0], [ 'config.change', [ 'if', [ 'eq', 'package', name ],
				[ 'run_script', '/etc/init.d/' + name, 'reload' ] ], 1000 ]);
			assertEq(length(service.triggers), name == 'consolelive' ? 2 : 1);
		}
		assertEq(m.state('consolelive').triggers[1], [ 'interface.*', [ 'if', [ 'eq', 'interface', 'lan' ],
			[ 'run_script', '/etc/init.d/consolelive', 'reload' ] ], 1000 ]);
		fs.writefile(m.panel, "config panel 'main'\n option enabled '1'\n");
		m.run('livepanel', 'reload');
		let panel = m.state('livepanel').instances.panel;
		assertEq(panel.command, [ '/usr/libexec/livepanel-service' ]);
		assertEq(panel.file, [ '/etc/config/livepanel' ]);
		assertEq(panel.term_timeout, 15);
		m.rt.settings({ enabled: 1, approved: 1, ps5_redirect: 1, ps5_chat: 1, mode: 'studio',
			publisher: '192.168.50.2', dy_client: 'test-client' });
		m.run('consolelive', 'reload');
		let all = m.state('consolelive').instances;
		assertEq(sort(keys(all)), [ 'accounts', 'comments', 'media' ]);
		assertEq(all.accounts.file, [ '/etc/config/consolelive' ]);
		assertEq(all.accounts.command, [ '/usr/libexec/consolelive-accounts' ]);
		assertEq(all.accounts.term_timeout, 8);
		assertEq(all.media.command, [ '/usr/libexec/consolelive' ]);
		assertEq(all.media.term_timeout, 35);
		assertEq(all.comments.command, [ '/usr/libexec/consolelive-chat' ]);
		assertEq(all.comments.term_timeout, 6);
		for (let item in [ all.media, all.comments ]) {
			assertEq(item.netdev, [ 'br-lan' ]);
			assertEq(item.env.CONSOLELIVE_ADDRESS, '192.168.50.1');
			assertEq(item.env.CONSOLELIVE_NETWORK, '192.168.50.0/24');
			assert(match(item.env.CONSOLELIVE_CONFIG, /^[0-9a-f]{64}$/));
		}
		for (let item in [ panel, ...values(all) ]) {
			assertEq(item.respawn, [ '3600', '5', '3' ]);
			assertEq(item.limits, { core: '0 0' });
			assertEq(item.stderr, true);
		}
		assertEq(m.actions(), 'set consolelive\nset livepanel\nset livepanel\nset consolelive\n');
	});
});

t.test('test_rc_common_preserves_guard_and_reinstall_choices', () => {
	withInit(m => {
		let nft = m.rt.base + '/nft.calls';
		m.rt.settings({ enabled: 1, approved: 1, ps5_redirect: 1, mode: 'http', publisher: '192.168.50.2' });
		m.run('consolelive', 'enable');
		m.run('consolelive', 'start');
		m.run('consolelive', 'reload', { OFFLINE: 1 });
		assertEq(m.state('consolelive').instances, {});
		m.run('consolelive', 'start', { PKG_UPGRADE: 1 });
		assert(m.state('consolelive').instances.media);
		assert(!fs.lstat(nft));
		m.run('livepanel', 'start', { PKG_UPGRADE: 1 });
		assertEq(m.state('livepanel'), null);
		assertEq(fs.readfile(nft), 'delete table ip consolelive_panel\n');
		m.rt.settings({ enabled: 0 });
		m.run('consolelive', 'reload');
		assertEq(m.state('consolelive').instances, {});
		assertEq(fs.readfile(nft), 'delete table ip consolelive_panel\ndelete table ip consolelive\n');
		assertEq(m.actions(), 'set consolelive\nset consolelive\ndelete consolelive\nset consolelive\n' +
			'delete consolelive\nset consolelive\n');
	});
});

t.test('test_rc_common_upgrade_start_respects_each_boot_setting', () => {
	withInit(m => {
		let upgrade = { PKG_UPGRADE: 1 };
		m.rt.settings({ enabled: 1, approved: 1, mode: 'http', publisher: '192.168.50.2' });
		fs.writefile(m.panel, "config panel 'main'\n option enabled '1'\n");
		for (let name, worker in { consolelive: 'media', livepanel: 'panel' }) {
			// A manual start works independently of the boot links.
			m.run(name, 'start');
			let original = m.state(name);
			assert(original.instances[worker]);
			m.run(name, 'enable');
			m.run(name, 'enabled', upgrade);
			let before = m.actions();
			m.run(name, 'start', upgrade);
			assertEq(m.actions(), before + 'delete ' + name + '\nset ' + name + '\n');
			assertEq(m.state(name), original);
			m.run(name, 'enabled');

			// Main skips start after this check. 25.12.5 calls it unconditionally.
			m.run(name, 'disable');
			before = m.actions();
			m.run(name, 'enabled', upgrade, true);
			assertEq(m.actions(), before);
			assertEq(m.state(name), original);
			m.run(name, 'start', upgrade);
			m.run(name, 'start', upgrade);
			assertEq(m.actions(), before + 'delete ' + name + '\n');
			assertEq(m.state(name), null);
			m.run(name, 'enabled', {}, true);
		}
	});
});

t.test('test_rc_common_rejection_never_restarts_or_cleans_up', () => {
	withInit(m => {
		let name = 'livepanel', control = m.rt.panel + '/control.sock';
		mkdirs(m.rt.panel);
		fs.writefile(control, 'active');
		fs.writefile(m.panel, "config panel 'main'\n option enabled '1'\n");
		m.run(name, 'start', { REJECT: 'set' }, true);
		m.run(name, 'start');
		for (let op in [ 'list', 'delete' ]) {
			m.run(name, 'restart', { REJECT: op }, true);
			assertEq(m.actions(), 'set livepanel\n');
			assertEq(fs.readfile(control), 'active');
			assert(!fs.lstat(m.rt.base + '/nft.calls'));
		}
		fs.unlink(m.panel);
		m.run(name, 'reload', {}, true);
		assertEq(m.actions(), 'set livepanel\n');
		m.run(name, 'shutdown');
		assert(!fs.lstat(control));
		assertEq(m.state(name), null);
		m.run(name, 'stop');
		assertEq(m.actions(), 'set livepanel\ndelete livepanel\n');
	});
});

t.test('test_reload_detects_stale_registration_and_waits_for_exit', () => {
	withInit(m => {
		let main = { enabled: 1, approved: 1, ps5_redirect: 1, mode: 'studio', publisher: '192.168.50.2' };
		m.rt.settings(main);
		m.run('consolelive', 'start');
		m.rt.settings({ ...main, publisher: '192.168.50.3' });
		m.run('consolelive', 'reload', { REJECT: 'set' }, true);
		assertEq(m.actions(), 'set consolelive\n');
	});
	for (let stuck in [ false, true ]) {
		let result = evaluate('service', `(() => {
			let count = 0;
			function list() {
				count++;
				return { livepanel: { instances: count == 1 ? { panel: { running: true } } : {} } };
			}
			try { service.verifyRegistration('livepanel', list, { panel: false }, input ? 0 : 1000); }
			catch (e) { return e.message; }
			return count;
		})()`, stuck);
		assertEq(result, stuck ? 'stop' : 2);
	}
});

t.test('test_new_install_keeps_defaults_and_starts_both_services', () => {
	withLifecycle(m => {
		for (let name in [ 'consolelive', 'livepanel' ]) {
			let path = m.rt.base + '/' + name;
			fs.writefile(path, fs.readfile(ROOT + '/root/etc/config/' + name));
			fs.chmod(path, 0644);
		}
		m.execute('post-install', {}, [ '1.0.0-r1' ]);
		for (let name in [ 'consolelive', 'livepanel' ]) {
			let path = m.rt.base + '/' + name;
			assertEq(fs.readfile(path), fs.readfile(ROOT + '/root/etc/config/' + name));
			assertEq(fs.stat(path).mode & 0777, 0600);
			assertEq(evaluate('core', 'core.config(input).main.enabled', name, { library: m.rt.modules }), '0');
		}
		for (let file in [ m.calls, m.rt.base + '/init-panel.calls' ])
			assertEq(trim(fs.readfile(file)), 'enable\nstart');
		assert(!fs.lstat(m.rt.base + '/nft.calls'));
	});
});

t.test('test_upgrade_and_reinstall_preserve_each_startup_choice', () => {
	for (let old in [ '1.0.0-r1', '1.0.0-r2' ])
		withLifecycle(m => {
			m.rt.settings({ enabled: 1, approved: 1, volume: 170 });
			let snapshot = fs.readfile(m.rt.config);
			m.rt.tool('init', 'echo "$@" >> "$0.calls"\n[ "$1" != enabled ]');
			m.execute('post-install', {}, [ '1.0.0-r2', old ]);
			assertEq(trim(fs.readfile(m.calls)), 'enabled\nstop');
			assertEq(trim(fs.readfile(m.rt.base + '/init-panel.calls')), 'enabled\nrestart');
			assertEq(fs.readfile(m.rt.config), snapshot);
		});
});

t.test('test_cleanup_only_accepts_current_firewall_tables', () => {
	withLifecycle(m => {
		let script = "import { removeTable } from 'consolelive.service'; removeTable(ARGV[0]);";
		for (let table in [ 'consolelive', 'consolelive_panel', 'consolelive_chat', 'other' ]) {
			let result = runCmd([ 'ucode', '-S', '-L', m.rt.modules, '-e', script, table ],
				{ env: { PATH: m.rt.base + ':' + getenv('PATH') } });
			assertEq(result.rc === 0, table == 'consolelive' || table == 'consolelive_panel');
		}
		assertEq(fs.readfile(m.rt.base + '/nft.calls'),
			'delete table ip consolelive\ndelete table ip consolelive_panel\n');
	});
});

t.test('test_failed_stop_prevents_cleanup', () => {
	for (let failure in [ 'absent', 'list', 'invalid', 'delete', 'active', 'timeout', 'ok' ]) {
		let result = evaluate('service', `(() => {
			let deleted = false, error = null;
			function call(op) {
				if (op == input)
					die('service');
				if (op == 'delete') {
					deleted = true;
					return;
				}
				if (input == 'invalid')
					return null;
				if (input == 'absent' || (deleted && input != 'active'))
					return {};
				let media = input == 'timeout' ? { pid: int(fs.readlink('/proc/self')) } : {};
				return { consolelive: { instances: { media } } };
			}
			try { service.stopInstances('consolelive', call, 0); }
			catch (e) { error = e.message; }
			return [ deleted, error ];
		})()`, failure);
		assertEq(result[0], index([ 'active', 'timeout', 'ok' ], failure) >= 0);
		assertEq(result[1], index([ 'absent', 'ok' ], failure) >= 0 ? null :
			(index([ 'active', 'timeout' ], failure) >= 0 ? 'stop' : 'service'));
	}
});

t.test('test_uninstall_drops_ephemeral_grants_only_on_real_removal', () => {
	withLifecycle(m => {
		let names = [ 'oauth-profile.json', 'douyin-web.json', 'profile.lock' ];
		for (let name in [ ...names, 'owned-profile.json' ])
			fs.writefile(m.work + '/' + name, '');
		m.execute('pre-deinstall', { PKG_UPGRADE: '1' });
		for (let name in names)
			assert(!!fs.lstat(m.work + '/' + name));
		m.execute('pre-deinstall');
		assertEq(split(rtrim(fs.readfile(m.calls), '\n'), '\n'), [ 'stop', 'disable' ]);
		let rem = filter(fs.lsdir(m.work) || [], n => n != '.' && n != '..');
		assertEq(rem, [ 'owned-profile.json' ]);
	});
});

t.test('test_refresh_rpc_after_removing_handlers', () => {
	withLifecycle(m => {
		let rpc = m.rt.base + '/rpc.calls';
		let cache = m.rt.base + '/luci-indexcache.screen.json';
		let other = m.rt.base + '/luci-indexcache-other';
		for (let path in [ cache, other ])
			fs.writefile(path, 'test');
		for (let skip in [ { PKG_UPGRADE: '1' }, { IPKG_NO_SCRIPT: '1' }, { IPKG_INSTROOT: '/image' } ])
			m.execute('postrm.uc', skip);
		m.execute('pre-deinstall');
		assert(!fs.lstat(rpc) && fs.lstat(cache));
		m.execute('postrm.uc');
		assertEq(fs.readfile(rpc), 'reload\n');
		assert(!fs.lstat(cache) && fs.lstat(other));
	});
});

t.test('test_image_build_never_changes_host', () => {
	withLifecycle(m => {
		for (let action in [ 'post-install', 'pre-deinstall' ])
			m.execute(action, { IPKG_INSTROOT: '/image' });
		assert(!fs.lstat(m.calls));
		assert(!fs.lstat(m.rt.base + '/nft.calls'));
	});
});

function servicePlan(fields, targets) {
	let main = { approved: '1', enabled: '1', mode: 'http', publisher: '192.168.50.66',
		interface: 'lan', ps5_redirect: '1', ...(fields || {}) };
	let net = { up: true, l3_device: 'br-lan', 'ipv4-address': [ { address: '192.168.50.1', mask: 24 } ] };
	return evaluate('service', "service.plan('consolelive', input[0], () => input[1])",
		[ { main, ...(targets || {}) }, net ]);
}

function selected(plan) {
	return filter([ 'accounts', 'media', 'comments' ], name => !!plan[name]);
}

t.test('test_ps5_chat_does_not_depend_on_a_primary_source_or_restart_video', () => {
	let original = servicePlan({ ps5_chat: '0' });
	assertEq(selected(original), [ 'media' ]);
	let active = servicePlan({ ps5_chat: '1' });
	assertEq(active.media, original.media);
	assertEq(active.subnet, '192.168.50.0/24');
	assert(active.comments);
	assertEq(selected(servicePlan({ ps5_redirect: '0', ps5_chat: '1' })), [ 'media' ]);
});

t.test('test_only_restart_affected_workers', () => {
	let main = { mode: 'studio', ps5_chat: '1', volume: '100', ps5_names: '0' };
	let original = servicePlan(main);
	assertEq(servicePlan({ ...main, volume: '200' }), original);
	let changed = servicePlan({ ...main, ps5_names: '1' });
	assertEq(changed.media, original.media);
	assert(changed.comments != original.comments);
	let target = { '.type': 'target', kind: 'bili', bili_secret: 'private-value' };
	let spec = servicePlan(main, { t: target });
	assertEq(spec.media, original.media);
	assert(spec.accounts);
	assert(index(sprintf('%J', spec), 'private-value') < 0);
	assertEq(selected(servicePlan({ ...main, enabled: '0' }, { t: target })), [ 'accounts' ]);
});

t.test('test_output_must_be_explicit_before_starting_media', () => {
	for (let mode in [ '', 'other', 'rtmp http', 'http', 'lan', 'rtmp', 'studio' ])
		assertEq(exists(servicePlan({ mode }), 'media'), index([ 'http', 'lan', 'rtmp', 'studio' ], mode) >= 0);
	for (let fields in [ { enabled: '0' }, { approved: '0' }, { publisher: '' }, { interface: 'lan;other' } ])
		assertEq(selected(servicePlan(fields)), []);
});

function withRpc(fn) {
	let rt = Runtime();
	let err;
	try {
		fs.mkdir(rt.media, 0700);
		function running() {
			for (let name in [ 'worker', 'chat_pid' ])
				fs.writefile(rt.media + '/' + name, PID + '\n');
			fs.writefile(rt.media + '/session', 'current\n');
			fs.writefile(rt.media + '/progress',
				'frame=5\nfps=25.5\nbitrate=105.2kbits/s\nout_time_us=12000000\naudio_volume=150\n');
		}
		fn({ rt, work: rt.media, running });
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
}

t.test('test_volume_failure_survives_rpc', () => {
	withRpc(r => {
		r.running();
		for (let n in [ -1, 0, 150 ]) {
			fs.writefile(r.work + '/progress', 'frame=1\naudio_volume=' + n + '\n');
			assertEq(r.rt.rpc('status').audio_volume, n);
		}
	});
});

t.test('test_connection_status_has_only_selected_public_references', () => {
	withRpc(r => {
		let a24 = replace(sprintf('%24s', ''), / /g, 'a');
		let b24 = replace(sprintf('%24s', ''), / /g, 'b');
		let c24 = replace(sprintf('%24s', ''), / /g, 'c');
		let targets = '';
		for (let row in [ [ 'external', 1, a24 ], [ 'external', 0, b24 ],
			[ 'rtmp', 1, c24 ], [ 'external', 1, 'nonpublic' ] ])
			targets += sprintf("config target\n option kind '%s'\n option enabled '%d'\n option service_ref '%s'\n",
				row[0], row[1], row[2]);
		for (let row in [ [ '0', c24, false ], [ '1', 'bad', false ], [ '1', c24, true ] ]) {
			r.rt.settings({ mode: 'studio', ext_chat: row[0], ext_chat_key: 'secret', ext_chat_ref: row[1] }, targets);
			let result = r.rt.rpc('status');
			assertEq(result.connection_version, 1);
			assertEq(result.saved_services, [ a24 ]);
			assert(index(sprintf('%J', result), 'secret') < 0);
			assertEq(exists(result, 'ext_chat_ref'), row[2]);
		}
	});
});

t.test('test_console_reports_delivery_only_for_a_joined_current_session', () => {
	withRpc(r => {
		r.rt.settings({ enabled: 1, ps5_redirect: 1, ps5_chat: 1 });
		r.running();
		for (let row in [
			[ '1', 'current', 1, 1, true ], [ '1', 'previous', 1, 1, false ],
			[ '1', 'current', 0, 1, false ], [ '1', 'current', 1, 0, false ],
			[ '0', 'current', 1, 1, false ]
		]) {
			fs.writefile(r.work + '/irc', sprintf('ready %d\n', row[2]));
			fs.writefile(r.work + '/chat', sprintf('off 0 0 %s feed %d\n', row[1], row[3]));
			let data = r.rt.rpc('status', {}, { env: { RULE: row[0] } });
			assert(!length(data.chat_sources));
			assertEq([ data.volume, data.audio_volume ], [ 100, 150 ]);
			assertEq([ data.fps, data.bitrate, data.duration ], [ 25, 105, 12 ]);
			assert(data.ps5_sent === row[4]);
			assertEq(data.irc, row[0] == '1' ? 'ready' : 'rules');
			assertEq(data.irc_clients, row[0] == '1' ? row[2] : 0);
		}
	});
});

t.test('test_diagnostics_do_not_invent_an_output', () => {
	withRpc(r => {
		for (let row in [ [ '', '' ], [ 'other', '' ], [ 'http', 'http' ], [ 'rtmp', 'rtmp' ] ]) {
			r.rt.settings({ mode: row[0], url: 'secret' });
			let result = r.rt.rpc('diagnose');
			assert(index(sprintf('%J', result), 'secret') < 0);
			assertEq(result.mode, row[1]);
		}
	});
});

t.test('test_rpc_methods_match_acl', () => {
	withRpc(r => {
		let methods = r.rt.rpc();
		let acl = json(fs.readfile(ROOT + '/root/usr/share/rpcd/acl.d/luci-app-consolelive.json'));
		let view = acl['luci-app-consolelive'].read.ubus.consolelive;
		let control = acl['luci-app-consolelive-admin'].write.ubus.consolelive;
		assertEq(sort(view), sort([ 'status', 'diagnose', 'comments', 'studio' ]));
		assertEq(sort(control), sort([ 'account', 'control', 'pair_chat', 'volume' ]));
		assertEq(methods.volume, { level: 0 });
		assertEq(sort(keys(methods)), sort([ ...view, ...control ]));
		assertEq(r.rt.rpc(null, null, { name: 'livepanel' }),
			{ status: {}, control: { action: 'string', input: 'string' } });
	});
});

t.test('test_comments_only_for_live_session', () => {
	withRpc(r => {
		r.running();
		let rows = [ { text: 'local' } ];
		fs.writefile(r.work + '/comments', sprintf('%J', { rows }));
		for (let row in [ [ 'ready', 'old', [] ], [ 'login', 'current', [] ], [ 'ready', 'current', rows ] ]) {
			fs.writefile(r.work + '/chat', sprintf('%s 1 0 %s feed\n', row[0], row[1]));
			assertEq(r.rt.rpc('comments').rows, row[2]);
		}
		runCmd([ 'touch', '-d', '@100', r.work + '/progress' ], { check: true });
		assertEq(r.rt.rpc('comments').rows, []);
		assertEq(r.rt.rpc('status').state, 'stalled');
	});
});

t.test('test_bounded_commands_use_literal_arguments_and_restore_descriptors', () => {
	assertEq(exercise('commands.uc'), 'OK\n');
});

t.test('test_makefile_and_package_layout', () => {
	let makefile = fs.readfile(ROOT + '/Makefile');
	for (let s in [
		'include ../../luci.mk',
		'LUCI_MINIFY_CSS:=0',
		'PKG_MAINTAINER:=arjenzhou <github@arjenzhou.com>',
		'LUCI_MAINTAINER:=$(PKG_MAINTAINER)',
		'LUCI_URL:=https://arjenzhou.com/consolelive/',
		'define Package/luci-app-consolelive/conffiles',
		'define Build/Prepare/luci-app-consolelive',
		'chmod 0600 $(PKG_BUILD_DIR)/root/etc/config/consolelive $(PKG_BUILD_DIR)/root/etc/config/livepanel',
		'/etc/config/consolelive',
		'/etc/config/livepanel',
		'PKG_RELEASE:=1'
	])
		assert(index(makefile, s) >= 0, 'missing in Makefile: ' + s);
	assert(!match(makefile, /\/(postinst|prerm|preinst)\b/));
	assert(index(makefile, 'Package/luci-app-consolelive/postrm:=$(file <./postrm.uc)\n') >= 0);
	assert(index(makefile, '#!/bin/sh') < 0);
	assert(index(makefile, 'PKG_VERSION:=1.0.0\n') >= 0);
	assert(fs.lstat(ROOT + '/po/templates/consolelive.pot')?.type == 'file');
	assert(fs.lstat(ROOT + '/po/zh_Hans/consolelive.po')?.type == 'file');
});

t.test('test_openwrt_sync_copies_package_files_only', () => {
	withTemp(luci => {
		fs.mkdir(luci + '/applications');
		runCmd([ 'sh', ROOT + '/scripts/openwrt-sync.sh', luci ], { check: true });
		let dest = luci + '/applications/luci-app-consolelive';
		let expected = filter(split(rtrim(fs.readfile(ROOT + '/scripts/package-files'), '\n'), '\n'), l => length(l) > 0);
		push(expected, 'Makefile', 'viewer_i18n.uc', 'postrm.uc', 'po/templates/consolelive.pot', 'po/zh_Hans/consolelive.po');
		let actual = [];
		let walk;
		walk = function(dir, pre) {
			for (let e in fs.lsdir(dir) || []) {
				if (e == '.' || e == '..') continue;
				let rel = pre ? pre + '/' + e : e;
				let full = dir + '/' + e;
				if (fs.lstat(full).type == 'directory') walk(full, rel);
				else push(actual, rel);
			}
		};
		walk(dest, '');
		assertEq(sort(actual), sort(expected));
		for (let rel in expected)
			assertEq(fs.readfile(dest + '/' + rel), fs.readfile(ROOT + '/' + rel), rel);
		for (let d in [ 'tests', 'docs', 'locales' ])
			assert(!fs.lstat(dest + '/' + d));
		let catalog = dest + '/po/zh_Hans/consolelive.po';
		fs.writefile(catalog, '# managed by Weblate\n');
		mkdirs(dest + '/po/de');
		fs.writefile(dest + '/po/de/consolelive.po', '# other language\n');
		fs.writefile(dest + '/root/stale', 'old');
		runCmd([ 'sh', ROOT + '/scripts/openwrt-sync.sh', luci ], { check: true });
		assert(!fs.lstat(dest + '/root/stale'));
		assertEq(fs.readfile(catalog), '# managed by Weblate\n');
		assertEq(fs.readfile(dest + '/po/de/consolelive.po'), '# other language\n');
		for (let extra in [ '/unexpected', '/po/de/script.sh' ]) {
			fs.writefile(dest + extra, 'unmanaged');
			assert(runCmd([ 'sh', ROOT + '/scripts/openwrt-sync.sh', luci ]).rc !== 0);
			assertEq(fs.readfile(dest + extra), 'unmanaged');
			fs.unlink(dest + extra);
		}
	});
});

t.test('test_makefile_and_build_dependencies_match', () => {
	let makefile = fs.readfile(ROOT + '/Makefile');
	let build = fs.readfile(ROOT + '/build.sh');
	let makeMatch = match(makefile, /(^|\n)LUCI_DEPENDS:=([^\n]+)/);
	let buildMatch = match(build, /--info[[:space:]]+"depends:([^"]+)"/);
	assert(makeMatch && buildMatch);
	let depSet = {};
	for (let tok in filter(split(makeMatch[2], /[[:space:]]+/), s => length(s) > 0))
		depSet[substr(tok, 0, 1) == '+' ? substr(tok, 1) : tok] = true;
	assertEq(buildMatch[1], '$depends');
	assert(index(build, 's/^LUCI_DEPENDS:=//p') >= 0);
	for (let req in [ 'ucode', 'ucode-mod-fs', 'ucode-mod-socket', 'ucode-mod-uci',
		'ucode-mod-ubus', 'ucode-mod-uloop', 'libffmpeg-full', 'ucode-mod-struct',
		'ucode-mod-digest', 'ucode-mod-io', 'ucode-mod-zlib', 'openssl-util' ])
		assert(depSet[req], 'missing dep ' + req);
	assert(index(makefile, 'LUCI_BUILD_DEPENDS:=ucode/host') >= 0);
	for (let dep in keys(depSet))
		assert(index(dep, 'python') < 0, dep);
});

function prepareBundle(base, failVerify) {
	let bundle = base + '/bundle';
	mkdirs(bundle + '/keys');
	fs.writefile(bundle + '/keys/consolelive.pem', 'PUBLIC KEY\n');
	let pkg = bundle + '/luci-app-consolelive-1.0.0-r1.apk';
	fs.writefile(pkg, 'fake-apk-payload');
	let sum = digest.sha256('fake-apk-payload');
	fs.writefile(pkg + '.sha256', sum + '  luci-app-consolelive-1.0.0-r1.apk\n');
	let installer = bundle + '/install.uc';
	fs.writefile(installer, fs.readfile(INSTALL));
	fs.chmod(installer, 0755);
	let log = base + '/apk.log';
	let fakeApk = base + '/fake-apk';
	let failBlock = failVerify ? 'if [ "$1" = "--keys-dir" ] && [ "$3" = "verify" ]; then exit 1; fi\n' : '';
	fs.writefile(fakeApk, '#!/bin/sh\nprintf "%s\\n" "$*" >> "' + log + '"\n' + failBlock + 'exit 0\n');
	fs.chmod(fakeApk, 0755);
	let keysDest = base + '/sys-keys';
	let env = { PATH: getenv('PATH'), APK: fakeApk, APK_KEYS_DIR: keysDest };
	return { bundle, pkg, log, keysDest, env };
}

t.test('test_installer_online_verifies_installs_key_and_resolves_deps', () => {
	withTemp(base => {
		let b = prepareBundle(base, false);
		runCmd([ 'ucode', b.bundle + '/install.uc' ], { env: b.env, clearEnv: true, check: true });
		let keyInstalled = b.keysDest + '/consolelive.pem';
		assert(fs.lstat(keyInstalled)?.type == 'file');
		assertEq(fs.stat(keyInstalled).mode & 0777, 0644);
		assertEq(split(rtrim(fs.readfile(b.log), '\n'), '\n'), [
			sprintf('--keys-dir %s/keys verify %s', b.bundle, b.pkg),
			'update',
			'add ' + b.pkg
		]);
	});
});

t.test('test_installer_offline_skips_system_key_and_network', () => {
	withTemp(base => {
		let b = prepareBundle(base, false);
		runCmd([ 'ucode', b.bundle + '/install.uc', '--offline' ], { env: b.env, clearEnv: true, check: true });
		assert(!fs.lstat(b.keysDest));
		assertEq(split(rtrim(fs.readfile(b.log), '\n'), '\n'), [
			sprintf('--keys-dir %s/keys verify %s', b.bundle, b.pkg),
			sprintf('--keys-dir %s/keys --no-network --repositories-file /dev/null add %s', b.bundle, b.pkg)
		]);
	});
});

t.test('test_reinstall_uses_the_verified_file_only_for_matching_version', () => {
	for (let installed in [ true, false ]) {
		withTemp(base => {
			let b = prepareBundle(base, false);
			if (!installed)
				fs.writefile(b.env.APK, replace(fs.readfile(b.env.APK), 'exit 0', 'test "$6" != info'));
			let res = runCmd([ 'ucode', './install.uc', '--reinstall' ],
				{ env: b.env, clearEnv: true, cwd: b.bundle });
			assertEq(res.rc === 0, installed, res.stderr);
			assert(!fs.lstat(b.keysDest));
			let local = sprintf('--keys-dir %s/keys --no-network --repositories-file /dev/null', b.bundle);
			let calls = [
				sprintf('--keys-dir %s/keys verify %s', b.bundle, b.pkg),
				local + ' info --installed luci-app-consolelive=1.0.0-r1'
			];
			if (installed)
				push(calls, local + ' add --force-reinstall ' + b.pkg);
			assertEq(split(rtrim(fs.readfile(b.log), '\n'), '\n'), calls);
		});
	}
});

t.test('test_installer_stops_before_copying_key_on_bad_hash_or_signature', () => {
	withTemp(base => {
		let b = prepareBundle(base, false);
		fs.writefile(b.pkg, 'tampered');
		let res = runCmd([ 'ucode', b.bundle + '/install.uc' ], { env: b.env, clearEnv: true });
		assert(res.rc !== 0);
		assert(!fs.lstat(b.keysDest));
		assert(!fs.lstat(b.log));
	});
	withTemp(base => {
		let b = prepareBundle(base, true);
		let res = runCmd([ 'ucode', b.bundle + '/install.uc' ], { env: b.env, clearEnv: true });
		assert(res.rc !== 0);
		assert(!fs.lstat(b.keysDest));
		assertEq(split(rtrim(fs.readfile(b.log), '\n'), '\n'), [
			sprintf('--keys-dir %s/keys verify %s', b.bundle, b.pkg)
		]);
	});
});

t.done();
