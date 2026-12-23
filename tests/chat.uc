#!/usr/bin/ucode
// Offline platform packets, local display leases and authenticated loopback ingress.
import * as fs from 'fs';
import * as socket from 'socket';
import * as struct from 'struct';
import * as zlib from 'zlib';
import { LIB, withTemp, runCmd, Runtime, Service, evaluate, exercise, assertEq, assertRaises, suite } from './ucode/harness.uc';

const PID = fs.readlink('/proc/self');

function parse(raw) {
	return evaluate('bili', `(() => {
		let result = [];
		bili.packets(hexdec(input), (op, body) => push(result, [op, hexenc(body)]));
		return result;
	})()`, hexenc(raw));
}

function httpPost(port, path, body, auth, content) {
	let sock = socket.connect('127.0.0.1', port);
	assert(sock, 'connect failed');
	let res, err;
	try {
		sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 3, 0 ]);
		let req = 'POST ' + path + ' HTTP/1.1\r\nHost: 127.0.0.1:' + port +
			'\r\nConnection: close\r\nContent-Type: ' + (content || 'application/json') +
			'\r\nAuthorization: Bearer ' + auth +
			'\r\nContent-Length: ' + length(body) + '\r\n\r\n' + body;
		assert(sock.send(req) == length(req));
		let raw = '';
		while (true) {
			let ch = sock.recv(4096);
			if (!ch || !length(ch)) break;
			raw += ch;
		}
		let sep = index(raw, '\r\n\r\n');
		assert(sep > 0);
		let status = int(split(split(substr(raw, 0, sep), '\r\n')[0], ' ')[1], 10);
		let obj = json(substr(raw, sep + 4));
		assertEq(obj.ok, status == 200);
		res = status;
	}
	catch (e) { err = e; }
	sock.close();
	if (err)
		die(err);
	return res;
}

let t = suite('chat');

t.test('test_bili_end_only_affects_matching_room_or_connection', () => {
	for (let row in [
		[ 'OPEN_LIVEROOM_LIVE_END', { room_id: 123 }, 'ended' ],
		[ 'OPEN_LIVEROOM_INTERACTION_END', { conn_id: 'one' }, 'connection_ended' ]
	]) {
		let event = { cmd: row[0], data: row[1] };
		assertEq(evaluate('bili', "bili.comment(input, '999', 'two')", event), null);
		assertRaises(() => evaluate('bili', "bili.comment(input, '123', 'one')", event), row[2]);
	}
});

t.test('test_bili_compressed_batch', () => {
	let event = { cmd: 'OPEN_LIVEROOM_DM', data: { room_id: 123, uname: '乙', msg: '新', msg_id: 'abc' } };
	let payload = sprintf('%J', event);
	function packet(op, data, version) {
		data ||= '';
		return struct.pack('>IHHII', length(data) + 16, 16, version || 0, op, 1) + data;
	}
	function compressed(data) {
		return packet(5, zlib.deflate(data), 2);
	}
	let group = packet(5, payload) + packet(3);
	assertEq(parse(compressed(group)), [ [ 5, hexenc(payload) ], [ 3, '' ] ]);
	assertEq(evaluate('bili', "bili.comment(input,'123')", event), { text: '新', id: 'abc' });
	assertEq(evaluate('bili', "bili.comment(input,'999')", event), null);
	let oversize = chr(0);
	while (length(oversize) < (1 << 20) + 1) oversize += oversize;
	oversize = substr(oversize, 0, (1 << 20) + 1);
	let zgroup = zlib.deflate(group);
	for (let raw in [
		substr(group, 0, -1),
		compressed(compressed(group)),
		compressed(oversize),
		packet(5, zgroup + 'junk', 2),
		packet(5, substr(zgroup, 0, -1), 2)
	])
		assertRaises(() => parse(raw));
});

t.test('test_filter_and_size_without_sender_fields', () => {
	let result = evaluate('comments', `(() => {
		let f = comments.feed(['spam','禁词']);
		for (let row in input) f.add(row[0],row[1],'account');
		let count=f.count(), filtered=f.filtered();
		for (let i=0;i<600;i++) f.add(''+i,''+i,'account');
		return [count, filtered, f.rows(), f.add('0','0','account')];
	})()`, [
		[ 'ＳＰＡＭ', 'a' ], [ '禁词', 'b' ], [ '消息', 'c' ], [ '消息', 'c' ],
		[ '重 复', null ], [ '重\n复', null ]
	]);
	assertEq(slice(result, 0, 2), [ 2, 2 ]);
	assertEq(length(result[2]), 30);
	assertEq(sort(keys(result[2][29])), [ 'at', 'text' ]);
	assertEq(result[3], '0');
});

t.test('test_unicode_folding_and_composition', () => {
	// Verify representative NFC/NFKC/casefold vectors and unicode.txt page integrity.
	let probes = [
		[ 'Ｅ\u0301', 'é', 'Ｅ\u0301' ],
		[ 'か\u3099', 'が', 'が' ],
		[ '\u1112\u1161\u11ab', '한', '한' ],
		[ 'Straße', 'strasse', 'Straße' ],
		[ 'A\u0315\u0300', 'à\u0315', 'À\u0315' ],
		[ '👩🏽', '👩🏽', '👩🏽' ],
		[ '⻔', '⻔', '⻔' ],
		[ '㏅', 'cd', '㏅' ],
		[ '𠀀', '𠀀', '𠀀' ],
		[ 'ＳＰＡＭ', 'spam', 'ＳＰＡＭ' ],
		[ 'ﬁle', 'file', 'ﬁle' ],
		[ 'Ω', 'ω', 'Ω' ]
	];
	let batch = map(probes, p => p[0]);
	let actual = evaluate('text', "map(input, s=>[text.folded(s),text.clean(s,300,'panel')])", batch);
	for (let i = 0; i < length(probes); i++) {
		assertEq(actual[i][0], probes[i][1], 'folded ' + probes[i][0]);
		assertEq(actual[i][1], probes[i][2], 'composed ' + probes[i][0]);
	}
	// Verify every page entry in unicode.txt parses cleanly and has valid 32-byte hex bitsets.
	let parts = split(fs.readfile(LIB + '/consolelive/unicode.txt'), '\n--\n');
	assertEq(length(parts), 2);
	let pages = filter(split(parts[1], '\n'), l => length(l) > 0);
	assert(length(pages) > 100);
	for (let line in pages) {
		let sp = index(line, ' ');
		assert(sp > 0);
		let data = json(substr(line, sp + 1));
		assert(match(data.printable, /^[0-9a-f]{64}$/));
	}
});

t.test('test_stale_publisher', () => {
	let rt = Runtime(), err;
	try {
		let work = rt.media;
		fs.mkdir(work);
		fs.writefile(work + '/worker', PID);
		let sid = replace(sprintf('%36s', ''), / /g, 'a');
		fs.writefile(work + '/session', sid);
		function read() { return evaluate('comments', 'comments.publisher(input)', work); }
		assertEq(read(), null);
		fs.writefile(work + '/progress', 'frame=1');
		assertEq(read(), sid);
		runCmd([ 'touch', '-d', '@1', work + '/progress' ], { check: true });
		assertEq(read(), null);
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
});

t.test('test_source_expiry_consent_revocation_and_nickname_privacy', () => {
	withTemp(work => {
		assertEq(exercise('chat.uc', { args: [ work ] }), 'OK');
	});
});

t.test('test_loopback_broker_policy', () => {
	let k32 = replace(sprintf('%32s', ''), / /g, 'x');
	function endpoint(address) {
		return evaluate('platforms', 'platforms.broker(input).endpoint', { broker: address, broker_key: k32 });
	}
	let address = 'http://127.0.0.1:18087';
	assertEq(endpoint(address), address);
	for (let bad in [ 'http://192.168.1.2:18087', 'http://localhost', 'http://127.0.0.1@invalid' ])
		assertRaises(() => endpoint(bad));
});

t.test('test_external_ingest', () => {
	for (let size in [ 32, 256 ]) {
		let key = '';
		for (let i = 0; i < size; i++) key += 'k';
		let app = Service('external.uc', [ key ]);
		let err;
		try {
			let data = { op: 'comment', id: 'id1', text: '欢迎' };
			let payload = sprintf('%J', data);
			let huge = 'a';
			while (length(huge) < 8193) huge += huge;
			huge = substr(huge, 0, 8193);
			assertEq(httpPost(app.port, '/v1/comments', payload, 'wrong'), 403);
			assertEq(httpPost(app.port, '/v1/other', payload, key), 404);
			assertEq(httpPost(app.port, '/v1/comments', payload, key, 'text/plain'), 415);
			assertEq(httpPost(app.port, '/v1/comments', 'bad', key), 400);
			assertEq(httpPost(app.port, '/v1/comments', huge, key), 413);
			assertEq(httpPost(app.port, '/v1/comments', payload, key), 200);
			assertEq(app.command(), [ data ]);
		}
		catch (e) { err = e; }
		app.stop();
		if (err)
			die(err);
	}
	let k31 = replace(sprintf('%31s', ''), / /g, 'k');
	let k257 = replace(sprintf('%257s', ''), / /g, 'k');
	let k40 = replace(sprintf('%40s', ''), / /g, 'k');
	for (let key in [ k31, k257, k40 + '\n', k40 + chr(0) ])
		assert(!evaluate('core', 'core.chatKey(input)', key));
});

t.test('test_pair_chat_never_changes_video', () => {
	let rt = Runtime(), err;
	try {
		let offer = { approved: true, ref: replace(sprintf('%24s', ''), / /g, 'a'),
			key: replace(sprintf('%64s', ''), / /g, 'x') };
		function pair(changes) {
			return rt.rpc('pair_chat', { ...offer, ...(changes || {}) });
		}
		assertEq(pair().error, 'disabled');
		rt.settings({ enabled: 1, approved: 1, ps5_redirect: 1, mode: 'studio' });
		assert(!pair({ approved: false }).ok);
		assert(!pair({ key: replace(sprintf('%40s', ''), / /g, 'x') + " '" }).ok);
		assert(pair().ok);
		let text = fs.readfile(rt.config);
		assert(index(text, "option ps5_names '0'") >= 0);
		assert(index(text, "option mode 'studio'") >= 0);
		for (let k in [ 'ext_chat', 'ps5_chat' ])
			assert(index(text, sprintf("option %s '1'", k)) >= 0);
		assertEq(fs.readfile(rt.base + '/init.calls'), 'reload\n');
		assertEq(pair({ ref: replace(sprintf('%24s', ''), / /g, 'b') }).error, 'conflict');
		assertEq(pair({ key: replace(sprintf('%64s', ''), / /g, 'y') }).error, 'conflict');
		assertEq(fs.readfile(rt.config), text);
		assert(index(sprintf('%J', rt.rpc('status')), offer.key) < 0);
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
});

t.done();
