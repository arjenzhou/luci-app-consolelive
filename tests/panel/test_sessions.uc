#!/usr/bin/ucode
// Exercise the compiled CGI/RPC contracts and the live ucode panel together.
import * as fs from 'fs';
import { Runtime, assertEq, suite } from '../ucode/harness.uc';
import { withPanel, TV, PEER, HOST } from './support.uc';

let t = suite('panel:sessions');

t.test('test_demo_pair_request_revoke_and_end', () => {
	withPanel(p => {
		assert(!p.display('request').ok);
		p.call('demo');
		assertEq(p.rt.display({ action: 'identify', channel: 'admin', ip: 'spoofed' }), { ok: true, ip: TV });
		assertEq(p.display('request'), { ok: true, ip: TV });
		let view = p.preview();
		assertEq(view.requests, [ TV ]);
		assertEq(view.rows[0].sample, 0);
		assertEq(view.rows[0].text, 'The picture and sound are clear');
		assert(!exists(p.status(), 'requests'));
		let args = { peer: TV, requested: true, approved: true, revision: view.revision };
		for (let change in [ { peer: PEER }, { revision: 'old' }, { approved: false } ])
			assert(!p.admin('pair', { ...args, ...change }).ok);
		let pin = p.call('pair', args).pin;
		assert(!!match(pin, /^[0-9]{8}$/));
		assert(!p.admin('pair', args).ok);
		assert(!p.display('pair', PEER, { code: pin }).ok);
		view = p.display('pair', TV, { code: pin });
		let token = view.token;
		assert(view.demo);
		assert(!exists(p.status(), 'token'));
		assert(!exists(p.status(), 'viewer'));
		assert(index(sprintf('%J', p.preview()), pin) < 0);
		assert(!p.display('pair', TV, { code: pin }).ok);
		assert(!p.display('control', TV, { token }).ok);
		assert(p.display('feed', TV, { token }).ok);
		assert(!p.display('feed', PEER, { token }).ok);
		assert(!p.admin('revoke', { revision: 'outdated' }).ok);
		p.call('revoke');
		assert(!p.display('feed', TV, { token }).ok);
		token = p.pair();
		assert(p.display('leave', TV, { token }).ok);
		assert(!p.display('feed', TV, { token }).ok);
		token = p.pair();
		p.advance(301);
		assert(!p.display('feed', TV, { token }).ok);
		assert(!p.status().demo);
	});
});

t.test('test_request_capacity_attempt_limit_expiry_and_network', () => {
	withPanel(p => {
		p.call('demo');
		for (let ip = 8; ip < 12; ip++)
			assert(p.display('request', '192.168.88.' + ip).ok);
		assert(!p.display('request', '192.168.88.12').ok);
		p.advance(121);
		assert(!length(p.preview().requests));
		let pin = p.pin();
		for (let i = 0; i < 5; i++)
			assert(!p.display('pair', TV, { code: 'bad' }).ok);
		assert(!p.display('pair', TV, { code: pin }).ok);
		pin = p.pin();
		p.advance(121);
		assert(!p.display('pair', TV, { code: pin }).ok);
		let token = p.pair();
		p.service.command({ network: false });
		assert(!p.display('feed', TV, { token }).ok);
		assert(!p.status().host);
		p.service.command({ network: true });
		assertEq(p.status().host, HOST);
		assert(!p.status().demo);
	});
});

t.test('test_bridge_sources_and_display_scope', () => {
	withPanel(p => {
		p.call('demo');
		assert(!p.bridge('comment', { text: 'hidden' }).ok);
		p.call('stop');
		assert(p.bridge('comment', { origin: 'ext', series: 'A', text: '外部' }).ok);
		assert(!p.admin('demo').ok);
		let token = p.pair();
		p.bridge('comment', { origin: 'account', series: 'B', text: '官方' });
		assert(!p.display('feed', TV, { token }).ok);
		assertEq(map(p.preview().rows, v => v.source), [ 'ext', 'ext' ]);
		p.bridge('end', { origin: 'ext', series: 'old' });
		assertEq(p.status().count, 2);
		p.bridge('end', { origin: 'ext', series: 'A' });
		assertEq(p.preview().rows[0].text, '官方');
		token = p.pair();
		p.bridge('comment', { origin: 'account', series: 'new', text: '新' });
		assert(!p.display('feed', TV, { token }).ok);
		assertEq(p.status().count, 1);
		token = p.pair();
		p.advance(91);
		assert(!p.display('feed', TV, { token }).ok);
		assertEq(p.status().count, 0);
	});
});

t.test('test_minimal_feed_retention_and_filter', () => {
	withPanel(p => {
		p.bridge('comment', { text: 'ＩＧＮＯＲＥ' });
		p.bridge('comment', { text: '本场\t消息' + chr(0), id: 'one' });
		p.bridge('comment', { text: '重复', id: 'one' });
		let rows = p.preview().rows;
		assertEq(length(rows), 1);
		assertEq(sort(keys(rows[0])), [ 'at', 'id', 'source', 'text' ]);
		assertEq(rows[0].text, '本场 消息');
		let chars = '';
		for (let i = 0; i < 190; i++) chars += '字';
		for (let i = 0; i < 40; i++)
			p.bridge('comment', { text: i + ' ' + chars });
		assertEq(p.status().count, 30);
		// Count UTF-8 codepoints (160 characters).
		let lastText = p.preview().rows[29].text;
		let cp = 0;
		for (let i = 0; i < length(lastText); i++)
			if ((ord(lastText, i) & 0xc0) != 0x80)
				cp++;
		assertEq(cp, 160);
		p.advance(50);
		p.bridge('heartbeat');
		p.advance(41);
		assert(!length(p.preview().rows));
		assertEq(p.status().states.ext, 'live');
	});
});

t.test('test_explicit_consent_and_separate_permissions', () => {
	withPanel(p => {
		for (let action in [ 'dy_start', 'bili_login', 'bili_project', 'video_start', 'ps5_start' ])
			assertEq(p.admin(action).error, 'permission');
		assert(!p.display('tv_identity').ok);
		assert(!p.display('demo').ok);
		assert(!p.rt.display({ action: 'demo' }, { channel: 'douyin' }).ok);
		assert(!p.rt.display({ action: 'identify' }, { env: { SERVER_ADDR: '192.168.88.2' } }).ok);
		assert(!exists(p.status(), 'fingerprint'));
		assertEq(p.call('tv_identity').fingerprint, '0000 ABCD');
	});
});

t.test('test_douyin_auth_replay_and_revoke', () => {
	withPanel(p => {
		let key = p.dy();
		assert(!p.dyEvent(key, 1, 'live_comment', null, { id: '1', text: 'before' }).ok);
		assert(!p.dyEvent(key, 1, 'heartbeat', TV).ok);
		assert(!p.dyEvent(key, 1, 'heartbeat', null, { room: '999' }).ok);
		assert(!p.dyEvent(key, 1, 'heartbeat', null, { ts: 1 }).ok);
		assert(!p.dyEvent(key, 1, 'heartbeat', null, { nickname: 'extra' }).ok);
		assert(!p.dyEvent('wrong').ok);
		assert(p.dyEvent(key).ok);
		assert(!p.dyEvent(key).ok);
		assert(p.dyEvent(key, 2, 'live_comment', null, { id: '7', text: '测试' }).ok);
		assert(p.dyEvent(key, 3, 'live_comment', null, { id: '7', text: '测试' }).ok);
		assert(!p.dyEvent(key, 4, 'live_comment', null, { id: '8', text: '测试', nickname: 'extra' }).ok);
		assertEq(p.status().count, 1);
		assert(index(sprintf('%J', p.preview()), key) < 0);
		assert(p.dyEvent(key, 4, 'end').ok);
		assert(!p.status().count);
		assert(!p.dyEvent(key, 5).ok);
		assert(p.dy() != key);
		p.advance(121);
		assertEq(p.status().states.douyin, 'timeout');
	});
});

t.test('test_viewer_qr_is_admin_only_and_never_carries_credentials', () => {
	let rt = Runtime(), err;
	try {
		function encode(u) {
			return rt.rpc('control', { action: 'display_qr', input: sprintf('%J', { url: u }) }, { name: 'livepanel' });
		}
		let link = 'https://router.lan:8443/livepanel/';
		let qrRow = replace(sprintf('%29s', ''), / /g, ' ');
		let expectedQr = [];
		for (let i = 0; i < 29; i++) push(expectedQr, qrRow);
		assertEq(encode(link), { ok: true, qr: expectedQr });
		assertEq(fs.readfile(rt.base + '/qrencode.input'), link);
		fs.unlink(rt.base + '/qrencode.input');
		for (let u in [ link + '?code=12345678', link + '#private', replace(link, 'https:', 'http:'),
			replace(link, 'router', 'admin@router'), 'https://router.lan/cgi-bin/luci', null ])
			assertEq(encode(u).error, 'invalid');
		assert(!rt.display({ action: 'display_qr', url: link }).ok);
		assert(!fs.lstat(rt.base + '/qrencode.input'));
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
});

t.test('test_https_cgi', () => {
	let rt = Runtime(), err;
	try {
		let raw = '{"action":"identify","channel":"admin","ip":"spoofed"}';
		for (let change in [
			{ HTTPS: 'off' }, { REQUEST_METHOD: 'GET' }, { CONTENT_TYPE: 'text/plain' },
			{ HTTP_ORIGIN: 'https://external.invalid' }, { CONTENT_LENGTH: '99999' },
			{ HTTP_X_FORWARDED_FOR: TV }, { QUERY_STRING: 'secret' },
			{ HTTP_FORWARDED: 'for=proxy' }, { HTTP_SEC_FETCH_SITE: 'cross-site' },
			{ PATH_INFO: '/x' }, { CONTENT_LENGTH: '4096' }
		])
			assert(index([ 'invalid', 'denied' ], rt.display(raw, { env: change }).error) >= 0);
		let big = '{}';
		while (length(big) < 8192) big += big;
		for (let bad in [ '[]', 'null', '{', big ])
			assertEq(rt.display(bad).error, 'invalid');
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
});

t.done();
