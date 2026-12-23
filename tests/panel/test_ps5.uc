#!/usr/bin/ucode
// PS5 forwarding is bound to the current source list and one live session.
import * as digest from 'digest';
import * as socket from 'socket';
import { Runtime, evaluate, assertEq, suite } from '../ucode/harness.uc';
import { withPanel, SESSION, TV } from './support.uc';

let t = suite('panel:ps5');

t.test('test_only_the_original_socket_and_session_can_receive', () => {
	let rt = Runtime(), err;
	let sock = socket.create(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK);
	try {
		let path = rt.base + '/ps5.sock';
		assert(sock && sock.bind(path));
		let result = evaluate('primary core', `(() => {
			let session=input[0], path=input[1], read=()=>primary.fingerprint(session);
			let b=primary.binding(session,['bili'],read,path);
			let valid=b.valid(core.millis()), sent=b.send('bili','hello');
			let other=b.send('douyin','blocked');
			session='changed';
			let stale=b.valid(core.millis()+2100), expired=b.valid(core.millis()+7000);
			b.close();
			return [valid,sent,other,stale,expired,b.send('bili','offline')];
		})()`, [ SESSION, path ]);
		assertEq(result, [ true, true, false, false, false, false ]);
		assertEq(json(sock.recv(2048)), { source: 'bili', text: 'hello', session: digest.sha256(SESSION) });
		assertEq(sock.recv(2048), null);
	}
	catch (e) { err = e; }
	sock?.close();
	rt.cleanup();
	if (err)
		die(err);
});

t.test('test_replacing_socket_does_not_transfer_consent', () => {
	let rt = Runtime(), err;
	try {
		let path = rt.base + '/ps5.sock';
		let result = evaluate('primary', `(() => {
			function bind() {
				let sock=socket.create(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK);
				assert(sock && sock.bind(input[1]));
				return sock;
			}
			let original=bind();
			let link=primary.binding(input[0],['bili'],()=>primary.fingerprint(input[0]),input[1]);
			assert(link.send('bili','first') && json(original.recv(2048)).text == 'first');
			original.close();
			assert(fs.unlink(input[1]));
			let replacement=bind();
			let sent=link.send('bili','test'), packet=replacement.recv(2048);
			replacement.close();
			link.close();
			return [sent,packet];
		})()`, [ SESSION, path ]);
		assertEq(result, [ false, null ]);
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
});

function ps5Start(p, changes) {
	let view = p.preview();
	return p.admin('ps5_start', { approved: true, revision: view.revision,
		sources: view.sources, session: SESSION, ...(changes || {}) });
}

t.test('test_no_secondary_screen_or_main_chat_source_required', () => {
	withPanel(p => {
		p.project();
		p.service.command({ message: 'before' });
		assert(ps5Start(p).ok);
		assertEq(p.status().pair, 'off');
		assert(!exists(p.status(), 'ps5_forwarding'));
		assert(p.preview().ps5_forwarding);
		p.service.command({ message: 'ignore me' });
		let sent = p.service.command({ message: '新消息', id: '1' });
		assertEq(sent.history, [ [ 'bili', '新消息' ] ]);
		p.bridge('comment', { text: 'from main' });
		assertEq(p.service.command().history, sent.history);
		p.call('ps5_stop');
		assert(!p.preview().ps5_forwarding);
		assertEq(p.service.command({ message: 'after' }).history, sent.history);
	});
});

t.test('test_refuse_stale_scope_and_non_admin_requests', () => {
	withPanel(p => {
		assert(!ps5Start(p).ok);
		p.project();
		for (let changes in [
			{ session: 'old' }, { revision: 'wrong' }, { approved: false },
			{ sources: [ 'douyin' ] }, { sources: [ 'bili', 'douyin' ] }
		])
			assert(!ps5Start(p, changes).ok);
		assert(!p.display('ps5_start', TV, { approved: true }).ok);
		assert(!p.rt.display({ action: 'ps5_start' }, { channel: 'douyin' }).ok);
	});
});

t.test('test_session_change_blocks_queued_messages_and_preserves_viewer', () => {
	withPanel(p => {
		p.project();
		assert(ps5Start(p).ok);
		let token = p.pair();
		p.service.command({ session: 'new', message: 'changed' });
		assert(!length(p.service.command().history));
		assert(p.preview().ps5_interrupted);
		assert(p.display('feed', TV, { token }).ok);
	});
});

t.test('test_source_change_and_heartbeat_timeout_end_forwarding', () => {
	withPanel(p => {
		p.project();
		assert(ps5Start(p).ok);
		let key = p.dy();
		assert(p.dyEvent(key).ok);
		assert(!p.preview().ps5_forwarding);
		assert(ps5Start(p).ok);
		assert(p.dyEvent(key, 2, 'live_comment', null, { id: '1', text: 'hello' }).ok);
		assertEq(p.service.command().history, [ [ 'douyin', 'hello' ] ]);
		p.advance(36);
		assert(!p.preview().ps5_forwarding);
		assertEq(p.status().states.bili, 'live');
		p.service.command({ end: true });
		assertEq(p.status().states.bili, 'ended');
	});
});

t.done();
