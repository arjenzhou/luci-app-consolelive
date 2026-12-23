#!/usr/bin/ucode
// Session identity, private interfaces and following the main input.
import * as digest from 'digest';
import { evaluate, assertEq, assertRaises, suite } from '../ucode/harness.uc';
import { withPanel, SESSION, TV, HOST } from './support.uc';

let t = suite('panel:primary');

t.test('test_project_status_only', () => {
	function current(ps5, changes) {
		let st = { enabled: true, state: 'streaming', session: SESSION, ps5_redirect: true,
			ps5_chat: true, irc: 'ready', irc_clients: 1, url: 'sensitive', ...(changes || {}) };
		return evaluate('primary', 'primary.current(...input)', [ !!ps5, st ]);
	}
	let hash = digest.sha256(SESSION);
	assertEq(current(false), hash);
	assertEq(current(true), hash);
	for (let change in [
		{ enabled: false }, { state: 'stalled' }, { session: 'stale' },
		{ session: '' }, { session: SESSION + '\n' }
	])
		assertEq(current(false, change), null);
	for (let change in [
		{ irc_clients: 0 }, { irc_clients: true }, { irc: 'rules' },
		{ ps5_chat: false }, { ps5_redirect: false }
	]) {
		assertEq(current(true, change), null);
		assertEq(current(false, change), hash);
	}
});

t.test('test_private_network', () => {
	let network = { host: HOST, subnet: '192.168.88.0/24' };
	assertEq(evaluate('primary', 'primary.peer(...input)', [ network, TV ]), TV);
	for (let addr in [ null, 12345, HOST, '192.168.88.0', '192.168.88.255', '::1', '127.0.0.1', '192.168.89.1' ])
		assertRaises(() => evaluate('primary', 'primary.peer(...input)', [ network, addr ]));
	for (let name in [ 'wan', 'wan6', 'loopback', 'bad.name', '-interface' ])
		assertRaises(() => evaluate('primary', "primary.settings({enabled:'1',network:input})", name));
	assertRaises(() => evaluate('primary', 'primary.fromStatus(input)', {
		l3_device: 'eth0', up: true, 'ipv4-address': [ { address: '198.51.100.1', mask: 24 } ]
	}));
});

t.test('test_requires_active_source_and_current_session', () => {
	withPanel(p => {
		assert(!p.admin('follow', { session: SESSION }).ok);
		p.call('demo');
		assert(!p.admin('follow', { session: 'old' }).ok);
		p.call('follow', { session: SESSION });
		assert(p.status().linked);
		assert(index(sprintf('%J', p.preview()), SESSION) < 0);
		assert(!p.admin('video_start', { peer: TV, approved: true }).ok);
		assert(!p.admin('follow', { session: SESSION }).ok);
	});
});

t.test('test_link_lost_clears_credentials_and_revokes_display', () => {
	withPanel(p => {
		let key = p.dy();
		assert(p.dyEvent(key).ok);
		p.call('follow', { session: SESSION });
		let token = p.pair();
		p.service.command({ valid: false });
		let st = p.status();
		assert(st.link_ended);
		assert(!st.linked);
		assert(!p.dyEvent(key, 2).ok);
		assert(!p.display('feed', TV, { token }).ok);
	});
});

t.test('test_unlink_leaves_the_separate_display_running', () => {
	withPanel(p => {
		p.call('demo');
		p.call('follow', { session: SESSION });
		let token = p.pair();
		p.call('unlink');
		p.service.command({ session: 'changed' });
		assert(!p.status().linked);
		assert(p.display('feed', TV, { token }).ok);
		p.call('stop');
		assert(!p.display('feed', TV, { token }).ok);
	});
});

t.done();
