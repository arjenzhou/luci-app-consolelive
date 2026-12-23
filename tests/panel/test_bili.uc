#!/usr/bin/ucode
// Exercise room grants, actual WSS framing, HTTPS and redirect handling on loopback.
import * as fs from 'fs';
import * as io from 'io';
import * as struct from 'struct';
import * as loop from 'uloop';
import { withStreams } from '../../root/usr/share/ucode/consolelive/descriptors.uc';
import { LIB, withTemp, runCmd, evaluate, exercise, freePort, waitFor, assertEq, assertRaises, suite } from '../ucode/harness.uc';

let t = suite('panel:bili');

t.test('test_web_grant_and_room', () => {
	for (let caseName in [ 'happy', 'room', 'refused', 'deny' ])
		assertEq(exercise('bili.uc', { args: [ caseName ] }), 'OK');
});

t.test('test_invalid_frames', () => {
	for (let raw in [
		'\x81\x00', '\x89\x80', '\x80\x00', '\x02\x01a\x82\x01b',
		'\x82\x7f' + struct.pack('>Q', (1 << 20) + 1), '\x82\x7e\x00\x02'
	])
		assertRaises(() => evaluate('websocket', `(() => {
			let receive=websocket.parser({message:()=>{}});
			receive(hexdec(input));
		})()`, hexenc(raw)), 'upstream');
});

t.test('test_http_response_limits', () => {
	function read(raw) {
		return evaluate('http', `(() => {
			let result, p=http.response((status,body)=>{result=[status,body];});
			for (let i=0; i<length(input);i+=3) p.feed(substr(input,i,3));
			if (!result) p.eof();
			return result;
		})()`, 'HTTP/1.1 200 OK\r\n' + raw);
	}
	assertEq(read('Content-Length: 2\r\n\r\n{}'), [ 200, '{}' ]);
	assertEq(read('X-Test: data\r\n\r\n{}'), [ 200, '{}' ]);
	for (let c in [
		'Content-Length: 300000\r\n\r\n', 'Content-Length: 10\r\n\r\nshort',
		'Content-Length: 1\r\nContent-Length: 1\r\n\r\nX',
		'Transfer-Encoding: chunked\r\nContent-Length: 3\r\n\r\nabc',
		'Transfer-Encoding: chunked\r\n\r\nF0000000\r\n', 'bad\r\n\r\n'
	])
		assertRaises(() => read(c));
});

function withTlsCert(fn) {
	withTemp(dir => {
		let cert = dir + '/cert', key = dir + '/server';
		runCmd([ 'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
			'-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1',
			'-keyout', key, '-out', cert ], { check: true });
		function serve(scheme, mode) {
			let port = freePort();
			let ready = dir + '/ready.' + port;
			let srvScript = dir + '/srv.' + port + '.uc';
			fs.writefile(srvScript, `
import * as fs from 'fs';
import * as io from 'io';
import * as digest from 'digest';
import * as loop from 'uloop';
import { withStreams } from 'consolelive.descriptors';

let port = ARGV[0], cert = ARGV[1], key = ARGV[2], ready = ARGV[3], mode = ARGV[4];
loop.init();

function readExact(fd, n) {
	let buf = '';
	while (length(buf) < n) {
		let ch = fd.read(n - length(buf));
		if (!ch || !length(ch)) return null;
		buf += ch;
	}
	return buf;
}

function receiveWs(fd, opcode) {
	let head = readExact(fd, 2);
	assert(head && ord(head, 0) == (128 | opcode));
	let b1 = ord(head, 1);
	assert((b1 & 128) != 0);
	let mask = readExact(fd, 4);
	let payload = readExact(fd, b1 & 127);
	let out = '';
	for (let i = 0; i < length(payload); i++)
		out += chr(ord(payload, i) ^ ord(mask, i % 4));
	return out;
}

let toSrv = fs.pipe(), fromSrv = fs.pipe();
let errfd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
let done = false;
let child = withStreams([ toSrv[0], fromSrv[1], errfd ], () =>
	loop.process('openssl', [ 's_server', '-accept', '127.0.0.1:' + port, '-cert', cert, '-key', key,
		'-naccept', '1', '-quiet', '-no_ign_eof' ], { PATH: getenv('PATH') }, () => { done = true; loop.end(); }));
toSrv[0].close();
fromSrv[1].close();
errfd?.close();

let hex = sprintf('0100007F:%04X 00000000:0000 0A', int(port, 10));
for (let i = 0; i < 200; i++) {
	if (index(fs.readfile('/proc/net/tcp') || '', hex) >= 0) break;
	sleep(10);
}
fs.writefile(ready, '1');

let raw = '';
while (index(raw, '\\r\\n\\r\\n') < 0) {
	let ch = fromSrv[0].read(1);
	if (!ch || !length(ch)) break;
	raw += ch;
}
let lines = split(substr(raw, 0, length(raw) - 4), '\\r\\n');
assert(index(lines[0], ' /local HTTP/1.1') >= 0, lines[0]);
let hdrs = {};
for (let i = 1; i < length(lines); i++) {
	let c = index(lines[i], ':');
	if (c > 0) hdrs[lc(substr(lines[i], 0, c))] = trim(substr(lines[i], c + 1));
}
if (exists(hdrs, 'content-length'))
	assert(readExact(fromSrv[0], int(hdrs['content-length'], 10)) == '{}');

if (mode == 'chunked') {
	toSrv[1].write('HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n');
	toSrv[1].write('4\\r\\n{"ok\\r\\n7\\r\\n":true}\\r\\n0\\r\\n\\r\\n');
	toSrv[1].flush();
}
else if (mode == 'redirect') {
	toSrv[1].write('HTTP/1.1 302 Found\\r\\nLocation: https://127.0.0.1:1/\\r\\n\\r\\n');
	toSrv[1].flush();
}
else if (mode == 'wss') {
	let nonce = hdrs['sec-websocket-key'];
	let accept = b64enc(hexdec(digest.sha1(nonce + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11')));
	toSrv[1].write('HTTP/1.1 101 Switching Protocols\\r\\nUpgrade: websocket\\r\\n' +
		'Connection: Upgrade\\r\\nSec-WebSocket-Accept: ' + accept + '\\r\\n\\r\\n');
	toSrv[1].flush();
	assert(receiveWs(fromSrv[0], 2) == 'hello');
	toSrv[1].write('\\x02\\x03abc\\x89\\x02hi');
	toSrv[1].flush();
	assert(receiveWs(fromSrv[0], 10) == 'hi');
	toSrv[1].write('\\x80\\x03def');
	toSrv[1].flush();
	readExact(fromSrv[0], 1);
}
toSrv[1].close();
fromSrv[0].close();
if (!done) {
	let t = loop.timer(3000, () => { system([ '/bin/kill', '-TERM', '' + child.pid() ]); loop.end(); });
	loop.run();
	t.cancel();
}
`);
			let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
			let errPath = dir + '/srv.' + port + '.err';
			let errFd = io.open(errPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
			loop.init();
			let exited = false, srvCode = null;
			let srv = withStreams([ nullFd, nullFd, errFd ], () =>
				loop.process('ucode', [ '-S', '-L', LIB, srvScript, '' + port, cert, key, ready, mode ],
					{ PATH: getenv('PATH') }, code => { exited = true; srvCode = code; loop.end(); }));
			nullFd?.close();
			errFd?.close();
			assert(srv);
			let result, err;
			try {
				waitFor(() => !!fs.lstat(ready), 4000, 'tls server ' + mode);
				let targetUrl = sprintf('%s://127.0.0.1:%d/local', scheme, port);
				result = json(exercise('tls.uc', { args: [ scheme, targetUrl, cert ] }));
			}
			catch (e) { err = e; }
			if (!exited) {
				let timer = loop.timer(3000, () => { system([ '/bin/kill', '-TERM', '' + srv.pid() ]); loop.end(); });
				loop.run();
				timer.cancel();
			}
			if (err)
				die(err);
			assertEq(srvCode, 0, fs.readfile(errPath) || '');
			return result;
		}
		fn({ cert, key, serve });
	});
}

t.test('test_https_chunked', () => {
	withTlsCert(c => {
		assertEq(c.serve('https', 'chunked'), { error: null, data: [ { ok: true } ] });
	});
});

t.test('test_no_http_or_ws_redirect', () => {
	withTlsCert(c => {
		assertEq(c.serve('https', 'redirect').error, 'http:302');
		assertEq(c.serve('wss', 'redirect').error, 'permission');
	});
});

t.test('test_verified_wss_mask_fragment_and_ping', () => {
	withTlsCert(c => {
		assertEq(c.serve('wss', 'wss'), { error: null, data: [ 'abcdef' ] });
	});
});

t.done();
