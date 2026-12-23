#!/usr/bin/ucode
// Offline unit tests for the optional ucode companion server and Douyin companion.
import * as fs from 'fs';
import * as io from 'io';
import * as digest from 'digest';
import * as socket from 'socket';
import * as loop from 'uloop';
import { compact, uuid } from '../root/usr/share/ucode/consolelive/core.uc';
import { withStreams } from '../root/usr/share/ucode/consolelive/descriptors.uc';
import { Jobs, handlePost, refusedStatus } from '../companion/server_lib.uc';
import { LiveCompanion } from '../companion/douyin.uc';
import { ROOT, withTemp, runCmd, exercise, freePort, waitFor, assertEq, assertRaises, suite } from './ucode/harness.uc';

function assertRefused(fn, status) {
	let caught = null;
	try { fn(); }
	catch (e) { caught = refusedStatus(e); }
	assert(caught != null, 'expected Refused');
	if (status != null)
		assertEq(caught, status);
}

function httpCall(port, method, path, body, headers) {
	let sock = socket.connect('127.0.0.1', port);
	assert(sock, 'connect failed');
	let res, err;
	try {
		sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 3, 0 ]);
		let req = method + ' ' + path + ' HTTP/1.1\r\nHost: 127.0.0.1:' + port + '\r\nConnection: close\r\n';
		for (let k, v in headers || {})
			req += k + ': ' + v + '\r\n';
		if (body != null)
			req += 'Content-Length: ' + length(body) + '\r\n';
		req += '\r\n' + (body || '');
		assert(sock.send(req) == length(req));
		let raw = '';
		while (true) {
			let ch = sock.recv(4096);
			if (!ch || !length(ch)) break;
			raw += ch;
		}
		let sep = index(raw, '\r\n\r\n');
		assert(sep > 0, 'bad http response');
		let lines = split(substr(raw, 0, sep), '\r\n');
		let status = int(split(lines[0], ' ')[1], 10);
		let hdrs = {};
		for (let i = 1; i < length(lines); i++) {
			let c = index(lines[i], ':');
			if (c > 0) hdrs[lc(substr(lines[i], 0, c))] = trim(substr(lines[i], c + 1));
		}
		res = { status, headers: hdrs, body: substr(raw, sep + 4) };
	}
	catch (e) { err = e; }
	sock.close();
	if (err)
		die(err);
	return res;
}

let t = suite('companion');

t.test('test_callback_paths_redirect_without_leaking_codes_or_accepting_wrong_provider', () => {
	withTemp(tmp => {
		let port = freePort();
		let ready = tmp + '/ready';
		let runner = tmp + '/run.uc';
		fs.writefile(runner, `
import * as fs from 'fs';
import * as loop from 'uloop';
import { Jobs, startServer } from '${ROOT}/companion/server_lib.uc';
loop.init();
let srv = startServer('127.0.0.1', int(ARGV[0], 10), Jobs(true),
	{ '/v1/router': 'router-only', '/v1/app': 'app-only' });
fs.writefile(ARGV[1], '' + srv.port);
loop.signal('SIGTERM', () => loop.end());
loop.run();
srv.close();
`);
		let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
		loop.init();
		let exited = false;
		let proc = withStreams([ nullFd, nullFd, nullFd ], () =>
			loop.process('ucode', [ '-S', runner, '' + port, ready ], { PATH: getenv('PATH') },
				() => { exited = true; loop.end(); }));
		nullFd?.close();
		assert(proc);
		let err;
		try {
			waitFor(() => !!fs.stat(ready), 4000, 'companion server');
			function req(path, op, key, language) {
				let hdrs = { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + (key || 'router-only') };
				if (language)
					hdrs['Accept-Language'] = language;
				return httpCall(port, op ? 'POST' : 'GET', path, op ? compact(op) : null, hdrs);
			}
			for (let row in [ [ 'douyin', 'douyin_web', 'a' ], [ 'bili', 'oauth', 'b' ] ]) {
				let app = row[0], kind = row[1], ch = row[2];
				let uid = replace(sprintf('%48s', ''), / /g, ch);
				let data = { op: 'open', id: uid, kind };
				assertEq(req('/v1/router', data, 'app-only').status, 403);
				assertEq(req('/v1/router', data).status, 200);
				let query = '/oauth?state=' + uid + '&code=private_code';
				let other = app == 'bili' ? 'douyin' : 'bili';
				assertEq(req('/' + other + query).status, 400);
				let r = req('/' + app + query);
				assertEq(r.status, 303);
				assertEq(r.headers.location, '/' + app + '/done');
				assertEq(r.headers['referrer-policy'], 'no-referrer');
				assertEq(r.headers['cache-control'], 'no-store');
				assert(index(r.body + sprintf('%J', r.headers), 'private_code') < 0);
				assertEq(req('/' + app + query).status, 400);
				for (let langPair in [
					[ '', 'en' ], [ 'en-US, zh-CN;q=0.8', 'en' ],
					[ 'fr, zh-CN;q=0.9, en;q=0.5', 'zh-Hans' ],
					[ 'zh-Hans', 'zh-Hans' ], [ 'zh;q=0', 'en' ],
					[ 'zh-BAD<script>', 'en' ]
				]) {
					let done = req(r.headers.location, null, null, langPair[0]);
					assertEq(done.status, 200);
					assert(index(done.body, sprintf('lang="%s"', langPair[1])) >= 0);
					assert(index(done.headers['cache-control'], 'no-store') >= 0);
					assert(index(done.body, 'private_code') < 0);
					assert(index(done.body, '<script>') < 0);
					assert(index(done.body, uid) < 0);
				}
				assertEq(req('/v1/app', { op: 'list' }).status, 403);
			}
		}
		catch (e) { err = e; }
		if (!exited) {
			system([ '/bin/kill', '-TERM', '' + proc.pid() ]);
			let timer = loop.timer(3000, () => loop.end());
			loop.run();
			timer.cancel();
		}
		if (err)
			die(err);
	});
});

t.test('test_providers_and_one_time_callbacks', () => {
	let jobs = Jobs(false);
	let uid = replace(sprintf('%48s', ''), / /g, '1');
	let job = { id: uid, kind: 'douyin_web' };
	jobs.router({ ...job, op: 'open' });
	let query = 'code=mock&state=' + uid;
	for (let pair in [ [ query, 'oauth' ], [ query + '&code=duplicate', 'douyin_web' ],
		[ query + '&state=' + uid, 'douyin_web' ] ])
		assertRefused(() => jobs.oauth(pair[0], pair[1]));
	jobs.oauth(query, 'douyin_web');
	assertRefused(() => jobs.oauth(query, 'douyin_web'));
	assertEq(jobs.router({ ...job, op: 'poll' }).result, { state: uid, code: 'mock' });
	jobs.router({ ...job, op: 'discard' });
	jobs.router({ ...job, op: 'open' });
	jobs.oauth('state=' + uid + '&error=access_denied', 'douyin_web');
	assertEq(jobs.router({ ...job, op: 'poll' }).state, 'denied');
});

t.test('test_mobile_login_is_not_a_broadcast_job', () => {
	let jobs = Jobs();
	let uid = replace(sprintf('%48s', ''), / /g, 'a');
	let live = replace(sprintf('%48s', ''), / /g, 'b');
	jobs.router({ op: 'open', id: uid, kind: 'device_login', label: '手机' });
	assertEq(jobs.app({ op: 'list' }), { ok: true, jobs: [] });
	assert(!jobs.router({ op: 'device', id: uid }).supports_login);
	jobs.router({ op: 'open', id: live, kind: 'douyin' });
	let result = jobs.app({ op: 'list', can_login: true });
	assertEq(result.logins, [ { id: uid, label: '手机' } ]);
	assertEq(map(result.jobs, item => item.id), [ live ]);
	assert(jobs.router({ op: 'device', id: uid }).supports_login);
	for (let attempt in [
		{ op: 'claim', id: uid, claim: replace(sprintf('%32s', ''), / /g, 'a') },
		{ op: 'login_result', id: live, authorized: true },
		{ op: 'login_result', id: uid, authorized: 1 }
	])
		assertRefused(() => jobs.app(attempt));
	let reply = { op: 'login_result', id: uid, authorized: true };
	jobs.app(reply);
	assertRefused(() => jobs.app(reply));
	assertEq(jobs.router({ op: 'poll', id: uid }).result, { authorized: true });
	assertEq(jobs.router({ op: 'poll', id: live }).state, 'waiting');
});

t.test('test_disabled_or_stale_device_cannot_confirm_login', () => {
	let uid = replace(sprintf('%48s', ''), / /g, 'a');
	assertRefused(() => Jobs(false).router({ op: 'open', id: uid, kind: 'device_login' }));
	let jobs = Jobs();
	jobs.router({ op: 'open', id: uid, kind: 'device_login' });
	jobs.jobs[uid].expires = 0;
	assertEq(jobs.app({ op: 'login_result', id: uid, authorized: true }).state, 'expired');
	assertEq(length(keys(jobs.jobs)), 0);
});

function makeStudio() {
	let jobs = Jobs(), uid = uuid(), claim = replace(sprintf('%48s', ''), / /g, 'c');
	return {
		jobs, uid, claim,
		router: (op, kw) => jobs.router({ id: uid, op, ...(kw || {}) }),
		app: (op, kw) => jobs.app({ id: uid, op, claim, ...(kw || {}) })
	};
}

t.test('test_grant_must_match_room_and_job', () => {
	let s = makeStudio();
	s.router('open', { kind: 'grant', open_id: 'one', biz_code: 'game' });
	let data = { third_live_uuid: s.uid, open_id: 'one', live_token: 'temp' };
	assertRefused(() => s.jobs.grant({ ...data, open_id: 'other' }));
	s.jobs.grant(data);
	s.jobs.grant(data);
	assertRefused(() => s.jobs.grant({ ...data, live_token: 'replacement' }));
	assertEq(s.router('poll').result.live_token, 'temp');
	s.router('discard');
	assertEq(s.router('poll').state, 'expired');
});

t.test('test_signed_grant_uses_original_bytes', () => {
	let s = makeStudio();
	s.router('open', { kind: 'grant', open_id: 'one', biz_code: 'game' });
	let body = compact({ content: { third_live_uuid: s.uid, live_token: 'token', open_id: 'one' } });
	let sig = digest.sha1('secret' + body);
	let hdrs = { 'content-type': 'application/json', 'x-bilibili-signature': sig, 'content-length': '' + length(body) };
	let auth = { '/bili/live': 'secret' };
	assertRefused(() => handlePost(s.jobs, auth, '/bili/live', hdrs, replace(body, 'token', 'other')));
	assert(handlePost(s.jobs, auth, '/bili/live', hdrs, body).ok);
	assertEq(s.router('poll').state, 'ready');
});

t.test('test_device_unknown_start_is_not_an_end_acknowledgement', () => {
	let s = makeStudio();
	s.router('open', { kind: 'douyin' });
	s.app('claim');
	s.app('uncertain');
	assertEq(s.router('poll').state, 'uncertain');
	assertEq(s.router('close').state, 'uncertain');
});

t.test('test_oauth_is_one_use', () => {
	let jobs = Jobs(), uid = replace(sprintf('%48s', ''), / /g, 'e');
	jobs.router({ id: uid, op: 'open', kind: 'oauth' });
	jobs.oauth('state=' + uid + '&code=from-platform');
	assertEq(jobs.router({ id: uid, op: 'poll' }).result.code, 'from-platform');
	assertRefused(() => jobs.oauth('state=' + uid + '&code=second'));
});

t.test('test_douyin_late_approval_and_claim_scope', () => {
	let s = makeStudio();
	s.router('open', { kind: 'douyin', title: 'game' });
	s.app('claim');
	assertRefused(() => s.jobs.app({ op: 'claim', claim: replace(sprintf('%40s', ''), / /g, 'a'), id: s.uid }));
	s.router('close');
	assertEq(s.app('started', { room_id: 'one', push_url: 'rtmp://example/live/key' }).state, 'closing');
	assert(!exists(s.router('poll'), 'result'));
	s.app('ended', { room_id: 'one' });
	assertEq(s.router('close').state, 'ended');
});

t.test('test_expired_lease_instructs_device_to_close', () => {
	let s = makeStudio();
	s.router('open', { kind: 'douyin' });
	s.app('claim');
	s.app('started', { room_id: 'one', push_url: 'rtmp://example/live/key' });
	assertRefused(() => s.router('keep', { room_id: 'other' }));
	s.router('keep', { room_id: 'one' });
	s.jobs.jobs[s.uid].expires = clock(true)[0] - 1;
	assertEq(s.app('status').state, 'closing');
	assertRefused(() => s.app('ended', { room_id: 'other' }));
});

t.test('test_official_event_minimization', () => {
	let key = replace(sprintf('%43s', ''), / /g, 'a');
	let sent = [];
	let link = LiveCompanion('192.168.88.1', 443, '115', key, {
		transport: (path, raw) => {
			assertEq(path, '/cgi-bin/livepanel-feed');
			assert(index(raw, 'excluded') < 0);
			push(sent, json(raw));
			return { status: 200, body: '{"ok":true}' };
		}
	});
	let payload = {
		msg_id: '11', msg_type: 2, msg_type_str: 'live_comment',
		content: '演示文字', nickname: 'excluded', avatar_url: 'excluded'
	};
	assertRaises(() => link.onInteraction(payload), 'heartbeat');
	link.heartbeat();
	assert(!link.onInteraction({ ...payload, msg_type_str: 'live_like' }));
	assert(link.onInteraction(payload));
	assertEq(json(sent[length(sent) - 1].body).text, '演示文字');
	link.end();
	assertEq(json(sent[length(sent) - 1].body).kind, 'end');
	assertEq(link.key, null);
});

t.test('test_bad_callbacks_do_not_consume_authorization_or_refresh_leases', () => {
	for (let kind in [ 'oauth', 'douyin_web' ]) {
		let s = makeStudio();
		s.router('open', { kind });
		for (let code in [ '', 'bad%20value', sprintf('%1025s', 'x') ]) {
			assertRefused(() => s.jobs.oauth('state=' + s.uid + '&code=' + code, kind));
			assertEq(s.router('poll').state, 'waiting');
		}
		s.jobs.oauth('state=' + s.uid + '&code=approved', kind);
		assertEq(s.router('poll').result.code, 'approved');
	}
	let s = makeStudio();
	s.router('open', { kind: 'douyin' });
	s.app('claim');
	let job = s.jobs.jobs[s.uid];
	job.device_at = 1;
	let before = compact(job);
	for (let value in [ null, 'https://example.invalid/key', 'rtmp://example.invalid/',
		'rtmp://example.invalid/' + replace(sprintf('%4096s', ''), / /g, 'x') ]) {
		assertRefused(() => s.app('started', { room_id: 'one', push_url: value }), 400);
		assertEq(compact(job), before);
	}
	let push_url = 'rtmps://example.invalid/live/temporary';
	s.app('started', { room_id: 'one', push_url });
	assertEq(s.router('poll').result, { room_id: 'one', push_url });
	job.device_at = 1;
	assertRefused(() => s.app('started', { room_id: 'two', push_url }), 409);
	assertEq(job.device_at, 1);
});

t.test('test_studio_details_use_unicode_character_boundaries', () => {
	for (let field in [ 'label', 'title', 'area' ]) {
		for (let ch in [ '播', '🎮' ]) {
			let s = makeStudio();
			let data = { kind: 'douyin' };
			for (let invalid in [ 'bad\nlabel', chr(255), replace(sprintf('%81s', ''), / /g, ch) ]) {
				data[field] = invalid;
				assertRefused(() => s.router('open', data), 400);
			}
			data[field] = replace(sprintf('%80s', ''), / /g, ch);
			s.router('open', data);
			assertEq(s.jobs.app({ op: 'list' }).jobs[0][field], data[field]);
		}
	}
	let s = makeStudio(), label = replace(sprintf('%27s', ''), / /g, '播');
	s.router('open', { kind: 'device_login', label });
	assertEq(s.jobs.app({ op: 'list', can_login: true }).logins[0].label, label);
});

t.test('test_mobile_claim_can_span_multiple_router_polls', () => {
	assertEq(exercise('confirmation.uc'), 'OK\n');
});

t.test('test_signed_handoff_over_verified_tls', () => {
	let result = runCmd([ 'unshare', '-Urn', 'ucode', '-S', ROOT + '/tests/ucode/handoff.uc' ], { check: true });
	assertEq(result.stdout, 'OK\n');
});

t.done();
