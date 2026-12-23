#!/usr/bin/ucode
// Offline account flows. All platform responses and SDK decisions are simulated.
import * as fs from 'fs';
import * as io from 'io';
import * as socket from 'socket';
import * as loop from 'uloop';
import { withStreams } from '../root/usr/share/ucode/consolelive/descriptors.uc';
import { compact, parameters, url } from '../root/usr/share/ucode/consolelive/core.uc';
import { ROOT, withTemp, Runtime, exercise, waitFor, assertEq, suite } from './ucode/harness.uc';

let t = suite('accounts');

for (let caseName in [ 'web', 'bili', 'sessions' ]) {
	t.test('grants_' + caseName, () => {
		withTemp(dir => {
			assertEq(exercise('accounts.uc', { args: [ dir, caseName ] }), 'OK');
		});
	});
}

function withAccountSocket(fn) {
	let rt = Runtime();
	let worker, exited = false, exitCode = null, err;
	try {
		fs.mkdir(rt.media, 0700);
		rt.settings({ enabled: '1', approved: '1', publisher: '192.168.50.66', mode: 'http' },
			"config target 'demo'\n option kind 'bili'\n option bili_client 'app'\n" +
			" option bili_secret 'private'\n option redirect 'https://account.invalid/callback'\n");
		let sockPath = rt.media + '/accounts.sock';
		function launch() {
			let entry = fs.readfile(ROOT + '/root/usr/libexec/consolelive-accounts');
			let script = rt.base + '/daemon.uc';
			fs.writefile(script, replace(replace(entry, '/etc/config/consolelive', rt.config),
				'/var/run/consolelive', rt.media));
			let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
			loop.init();
			worker = withStreams([ nullFd, nullFd, nullFd ], () =>
				loop.process('ucode', [ '-S', '-L', rt.modules, script ], { PATH: getenv('PATH') },
					code => { exited = true; exitCode = code; loop.end(); }));
			nullFd?.close();
			assert(worker, 'failed to launch consolelive-accounts');
			waitFor(() => fs.lstat(sockPath)?.type == 'socket', 3000, 'accounts.sock');
			assertEq(fs.stat(sockPath).mode & 0777, 0600);
		}
		function request(action, fields) {
			return rt.rpc('account', { action, profile: 'target:demo', ...(fields || {}) });
		}
		function row() {
			let rows = request('list').accounts;
			assertEq(length(rows), 1);
			assert(!exists(rows[0], 'link'));
			assert(index(sprintf('%J', rows[0]), 'private') < 0);
			return rows[0];
		}
		fn({ rt, sockPath, launch, request, row });
	}
	catch (e) { err = e; }
	if (worker && !exited) {
		system([ '/bin/kill', '-TERM', '' + worker.pid() ]);
		let timer = loop.timer(5000, () => { system([ '/bin/kill', '-KILL', '' + worker.pid() ]); loop.end(); });
		loop.run();
		timer.cancel();
	}
	let sockLeft = fs.lstat(rt.media + '/accounts.sock');
	rt.cleanup();
	if (err)
		die(err);
	if (worker) {
		assertEq(exitCode, 0);
		assert(!sockLeft);
	}
}

t.test('test_local_qr_only_on_show_and_reject_stale_config', () => {
	withAccountSocket(a => {
		assert(!a.request('list').running);
		a.launch();
		let orig = a.row().revision;
		assert(a.request('login', { revision: orig }).ok);
		let rev = a.row().revision;
		assert(!a.request('show', { revision: orig }).ok);
		assert(!fs.lstat(a.rt.base + '/qrencode.input'));
		let result = a.request('show', { revision: rev });
		let qrRow = replace(sprintf('%29s', ''), / /g, ' ');
		let expectedQr = [];
		for (let i = 0; i < 29; i++) push(expectedQr, qrRow);
		assertEq(result.qr, expectedQr);
		assertEq(fs.readfile(a.rt.base + '/qrencode.input'), result.link);
		let state = parameters(url(result.link, [ 'https' ]).query).state;
		let cbUrl = 'https://account.invalid/callback?state=' + state + '&error=denied';
		assert(a.request('submit', { revision: rev, value: cbUrl }).ok);
		assertEq(a.row().error, 'denied');
		assert(!fs.lstat(a.rt.media + '/oauth-demo.json'));
		a.rt.settings({});
		assertEq(a.request('list').error, 'stale');
	});
});

t.test('test_proxy_login_only_for_current_unlocked_studio_target', () => {
	withAccountSocket(a => {
		fs.writefile(a.rt.config, replace(fs.readfile(a.rt.config), "'http'", "'studio'"));
		a.launch();
		assertEq(a.row().error, 'unavailable');
		let studioPath = a.rt.media + '/control.sock';
		let receivedPath = a.rt.base + '/studio-req.json';
		let helper = a.rt.base + '/studio-srv.uc';
		fs.writefile(helper, `
import * as fs from 'fs';
import * as socket from 'socket';
let s = socket.create(socket.AF_UNIX, socket.SOCK_STREAM);
assert(s && s.bind(ARGV[0]) && s.listen(2));
fs.writefile(ARGV[1], '1');
let c = s.accept();
assert(c);
let data = c.recv(4096);
fs.writefile(ARGV[2], data);
c.send('{"ok":true}\\n');
c.close();
s.close();
`);
		let readyPath = a.rt.base + '/studio-ready';
		let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
		let helperDone = false;
		let srv = withStreams([ nullFd, nullFd, nullFd ], () =>
			loop.process('ucode', [ '-S', helper, studioPath, readyPath, receivedPath ],
				{ PATH: getenv('PATH') }, () => { helperDone = true; loop.end(); }));
		nullFd?.close();
		assert(srv);
		let err;
		try {
			waitFor(() => !!fs.lstat(readyPath), 3000, 'studio mock');
			function report(state) {
				let r = { id: 'demo', kind: 'bili', state, challenge: state == 'oauth' ? 'oauth' : '',
					revision: 'a', login_revision: 'b', authorized: false };
				fs.writefile(a.rt.media + '/studio', compact({ active: true, updated: time(), targets: [ r ] }));
			}
			report('oauth');
			assertEq(a.row().state, 'pending');
			assert(a.request('cancel', { revision: 'a.b' }).ok);
			waitFor(() => !!fs.lstat(receivedPath), 3000, 'studio request');
			assertEq(json(fs.readfile(receivedPath)), {
				action: 'cancel_login', profile: 'demo', value: '', revision: 'a', login_revision: 'b'
			});
			report('grant');
			assert(a.row().locked);
			for (let action in [ 'show', 'submit', 'forget', 'cancel' ])
				assertEq(a.request(action, { revision: 'a.b' }).error, 'owned');
		}
		catch (e) { err = e; }
		if (!helperDone) {
			system([ '/bin/kill', '-TERM', '' + srv.pid() ]);
			let timer = loop.timer(2000, () => loop.end());
			loop.run();
			timer.cancel();
		}
		if (err)
			die(err);
	});
});

t.done();
