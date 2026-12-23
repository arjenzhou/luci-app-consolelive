#!/usr/bin/ucode
// Real FFmpeg encoders, local RTMP listeners and ephemeral TLS identities.
import * as fs from 'fs';
import * as io from 'io';
import * as socket from 'socket';
import * as loop from 'uloop';
import { withStreams } from '../../root/usr/share/ucode/consolelive/descriptors.uc';
import { ROOT, LIB, withTemp, runCmd, freePort, waitFor, assertEq, suite } from '../ucode/harness.uc';

const PORT = 11945;
const INPUT = sprintf('rtmp://127.0.0.1:%d/livepanel/game', PORT);
const FFMPEG = getenv('FFMPEG') || 'ffmpeg';

function startRelay(tmp, destination, sender, ca) {
	let optFile = tmp + '/relay-opts.json';
	fs.writefile(optFile, sprintf('%J', { destination, sender: sender || '127.0.0.1', ca: ca || null }));
	let inFd = io.open(optFile, io.O_RDONLY | io.O_CLOEXEC);
	let pair = socket.pair(socket.SOCK_STREAM | socket.SOCK_CLOEXEC);
	assert(pair);
	let errPath = tmp + '/relay.err';
	let errFd = io.open(errPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
	loop.init();
	let exited = false, code = null, buf = '', eof = false, lines = [];
	let reader = pair[0];
	reader.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 0, 0 ]);
	let handle;
	handle = loop.handle(reader.fileno(), () => {
		let chunk = reader.recv(4096);
		if (!chunk || !length(chunk)) {
			eof = true;
			handle.delete();
			loop.end();
			return;
		}
		buf += chunk;
		let nl;
		while ((nl = index(buf, '\n')) >= 0) {
			push(lines, substr(buf, 0, nl));
			buf = substr(buf, nl + 1);
		}
		if (length(lines))
			loop.end();
	}, loop.ULOOP_READ);
	let proc = withStreams([ inFd, pair[1], errFd ], () =>
		loop.process('ucode', [ '-S', '-L', LIB, ROOT + '/tests/ucode/relay.uc' ],
			{ PATH: getenv('PATH') }, c => { exited = true; code = c; loop.end(); }));
	inFd.close();
	pair[1].close();
	errFd?.close();
	assert(proc, 'failed to start relay.uc');
	function event() {
		let timedOut = false;
		let timer = loop.timer(12000, () => { timedOut = true; loop.end(); });
		while (!length(lines) && !eof && !timedOut)
			loop.run();
		timer.cancel();
		assert(length(lines), 'unexpected EOF or timeout from relay.uc: ' + (fs.readfile(errPath) || ''));
		return json(shift(lines));
	}
	function stop() {
		if (!exited) {
			system([ '/bin/kill', '-TERM', '' + proc.pid() ]);
			let dead = false;
			let timer = loop.timer(4000, () => { system([ '/bin/kill', '-KILL', '' + proc.pid() ]); dead = true; loop.end(); });
			while (!exited && !dead)
				loop.run();
			timer.cancel();
		}
		handle?.delete();
		reader.close();
		return code;
	}
	function waitExit() {
		let dead = false;
		let timer = loop.timer(5000, () => { system([ '/bin/kill', '-KILL', '' + proc.pid() ]); dead = true; loop.end(); });
		while (!exited && !dead)
			loop.run();
		timer.cancel();
		handle?.delete();
		reader.close();
		return code;
	}
	assertEq(event(), [ 'waiting', 0 ]);
	return { pid: proc.pid(), event, stop, waitExit };
}

let t = suite('panel:local');

t.test('test_wrong_sender', () => {
	withTemp(tmp => {
		let relay = startRelay(tmp, 'rtmp://127.0.0.1:1/no/target', '127.0.0.2');
		let sock = socket.connect('127.0.0.1', PORT);
		let err;
		try {
			assert(sock);
			sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 2, 0 ]);
			assertEq(sock.recv(1) || '', '');
			system([ '/bin/kill', '-TERM', '' + relay.pid ]);
			assertEq(relay.event(), [ 'off', 0 ]);
		}
		catch (e) { err = e; }
		sock?.close();
		relay.stop();
		if (err)
			die(err);
	});
});

t.test('test_abort_during_handshake', () => {
	withTemp(tmp => {
		let relay = startRelay(tmp, 'rtmp://127.0.0.1:1/no/target');
		let sock = socket.connect('127.0.0.1', PORT);
		let err;
		try {
			assert(sock);
			sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 2, 0 ]);
			assertEq(relay.event(), [ 'starting', 0 ]);
			system([ '/bin/kill', '-TERM', '' + relay.pid ]);
			assertEq(relay.event(), [ 'off', 0 ]);
			assertEq(sock.recv(1) || '', '');
		}
		catch (e) { err = e; }
		sock?.close();
		relay.stop();
		if (err)
			die(err);
	});
});

function transfer(secure) {
	withTemp(tmp => {
		let outPort = freePort();
		let outUrl = sprintf('rtmp://127.0.0.1:%d/app/game', outPort);
		let dest = tmp + '/stream.flv';
		let destination = outUrl, cert = null;
		let procs = [];

		function spawnBg(prog, args) {
			let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
			let errPath = tmp + '/bg-' + length(procs) + '.err';
			let errFd = io.open(errPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
			let item = { exited: false, code: null, errPath };
			item.proc = withStreams([ nullFd, nullFd, errFd ], () =>
				loop.process(prog, args, { PATH: getenv('PATH') }, c => { item.exited = true; item.code = c; loop.end(); }));
			nullFd?.close();
			errFd?.close();
			assert(item.proc, 'failed to spawn ' + prog);
			push(procs, item);
			return item;
		}

		loop.init();
		let relay, err;
		try {
			if (secure) {
				cert = tmp + '/local.crt';
				let key = tmp + '/local.key';
				runCmd([ 'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
					'-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1',
					'-keyout', key, '-out', cert ], { check: true });
				let tlsPort = freePort();
				let proxyScript = tmp + '/tls-proxy.uc';
				let proxyReady = tmp + '/proxy.ready';
				// Pure ucode + openssl s_server bidirectional TLS proxy to local RTMP sink.
				fs.writefile(proxyScript, `
import * as fs from 'fs';
import * as io from 'io';
import * as socket from 'socket';
import * as loop from 'uloop';
import { withStreams } from 'consolelive.descriptors';
import { channel } from 'consolelive.stream';

let tlsPort = int(ARGV[0], 10), sinkPort = int(ARGV[1], 10);
let cert = ARGV[2], key = ARGV[3], ready = ARGV[4];
loop.init();

let pIn = socket.pair(socket.SOCK_STREAM | socket.SOCK_CLOEXEC);
let pOut = socket.pair(socket.SOCK_STREAM | socket.SOCK_CLOEXEC);
let errFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
let child = withStreams([ pIn[1], pOut[1], errFd ], () =>
	loop.process('openssl', [ 's_server', '-accept', '127.0.0.1:' + tlsPort, '-cert', cert, '-key', key,
		'-naccept', '1', '-quiet', '-no_ign_eof' ], { PATH: getenv('PATH') }, () => loop.end()));
pIn[1].close(); pOut[1].close(); errFd?.close();

let hex = sprintf('0100007F:%04X 00000000:0000 0A', tlsPort);
for (let i = 0; i < 200; i++) {
	if (index(fs.readfile('/proc/net/tcp') || '', hex) >= 0) break;
	sleep(10);
}
fs.writefile(ready, '1');

let sink, sinkCh, inCh, outCh, pending = [];
function closeAll() {
	inCh?.close(); outCh?.close(); sinkCh?.close();
	system([ '/bin/kill', '-TERM', '' + child.pid() ]);
	loop.end();
}
function ensureSink() {
	if (sinkCh) return;
	sink = socket.create(socket.AF_INET, socket.SOCK_STREAM | socket.SOCK_NONBLOCK);
	sink.connect({ address: '127.0.0.1', port: sinkPort });
	sinkCh = channel(sink, {
		data: d => { if (!inCh.write(d)) closeAll(); },
		close: () => closeAll()
	}, 1048576);
}
inCh = channel(pIn[0], { close: () => closeAll() }, 1048576);
outCh = channel(pOut[0], {
	data: d => {
		ensureSink();
		if (!sinkCh.write(d)) closeAll();
	},
	close: () => closeAll()
}, 1048576);
loop.signal('SIGTERM', () => closeAll());
loop.run();
`);
				spawnBg('ucode', [ '-S', '-L', LIB, proxyScript, '' + tlsPort, '' + outPort, cert, key, proxyReady ]);
				waitFor(() => !!fs.lstat(proxyReady), 4000, 'tls proxy');
				destination = sprintf('rtmps://localhost:%d/app/game', tlsPort);
			}

			let sink = spawnBg(FFMPEG, [ '-nostdin', '-hide_banner', '-loglevel', 'error',
				'-listen', '1', '-f', 'flv', '-i', outUrl, '-c', 'copy', dest ]);
			let sinkHex = sprintf('0100007F:%04X 00000000:0000 0A', outPort);
			waitFor(() => index(fs.readfile('/proc/net/tcp') || '', sinkHex) >= 0, 4000, 'ffmpeg sink');

			relay = startRelay(tmp, destination, '127.0.0.1', cert);
			let sender = spawnBg(FFMPEG, [ '-nostdin', '-hide_banner', '-loglevel', 'error',
				'-re', '-f', 'lavfi', '-i', 'testsrc2=s=256x144:r=24',
				'-f', 'lavfi', '-i', 'sine=frequency=480:sample_rate=44100',
				'-t', '6', '-c:v', 'libx264', '-threads', '1', '-preset', 'ultrafast',
				'-tune', 'zerolatency', '-g', '24', '-c:a', 'aac', '-f', 'flv', INPUT ]);

			assertEq(relay.event(), [ 'starting', 0 ]);
			assertEq(relay.event()[0], 'sending');

			let procdir = '/proc/' + relay.pid;
			if (fs.stat(procdir) && trim(runCmd([ 'id', '-u' ], { check: true }).stdout) != '0') {
				for (let f in [ 'cmdline', 'environ' ]) {
					let raw = fs.readfile(procdir + '/' + f) || '';
					assert(index(raw, '/app/game') < 0);
					assert(index(raw, 'rtmp://') < 0);
					assert(index(raw, 'rtmps://') < 0);
				}
			}

			let endEvent = relay.event();
			assertEq(endEvent[0], 'ended');
			assert(endEvent[1] > 50000, 'bytes=' + endEvent[1]);
			assertEq(relay.waitExit(), 0);
			relay = null;

			let waitStart = clock(true)[0];
			while ((!sender.exited || !sink.exited) && clock(true)[0] - waitStart < 10) {
				let timer = loop.timer(300, () => loop.end());
				loop.run();
				timer.cancel();
			}
			assertEq(sender.code, 0, fs.readfile(sender.errPath) || '');
			assert(fs.stat(dest)?.size > 10000, fs.readfile(sink.errPath) || '');
			runCmd([ FFMPEG, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror',
				'-i', dest, '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-' ], { check: true });
		}
		catch (e) { err = e; }
		relay?.stop();
		for (let item in procs)
			if (!item.exited)
				system([ '/bin/kill', '-TERM', '' + item.proc.pid() ]);
		if (err)
			die(err);
	});
}

t.test('test_ffmpeg_copy', () => transfer(false));
t.test('test_ffmpeg_rtmps', () => transfer(true));

t.test('test_tls_fails_closed', () => {
	withTemp(tmp => {
		function issue(name, host) {
			let cert = tmp + '/' + name + '.crt', key = tmp + '/' + name + '.key';
			runCmd([ 'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
				'-subj', '/CN=' + host, '-addext', 'subjectAltName=DNS:' + host,
				'-keyout', key, '-out', cert ], { check: true });
			return [ cert, key ];
		}
		let good = issue('right', 'localhost');
		let wrong = issue('wrong', 'unrelated.invalid');
		for (let cfg in [ [ good[0], good[1], wrong[0] ], [ wrong[0], wrong[1], wrong[0] ] ]) {
			let srvPort = freePort();
			let outPath = tmp + '/s_out.' + srvPort;
			let errPath = tmp + '/s_err.' + srvPort;
			let inPipe = fs.pipe();
			let outFd = io.open(outPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
			let errFd = io.open(errPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
			loop.init();
			let srvDone = false;
			let srv = withStreams([ inPipe[0], outFd, errFd ], () =>
				loop.process('openssl', [ 's_server', '-accept', '127.0.0.1:' + srvPort,
					'-cert', cfg[0], '-key', cfg[1], '-naccept', '1', '-tlsextdebug' ],
					{ PATH: getenv('PATH') }, () => { srvDone = true; loop.end(); }));
			inPipe[0].close(); outFd.close(); errFd.close();
			let hex = sprintf('0100007F:%04X 00000000:0000 0A', srvPort);
			waitFor(() => index(fs.readfile('/proc/net/tcp') || '', hex) >= 0, 4000, 'tls fail-closed server');

			let outUrl = sprintf('rtmps://localhost:%d/app/game', srvPort);
			let relay = startRelay(tmp, outUrl, '127.0.0.1', cfg[2]);
			let senderNull = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
			let senderDone = false;
			let sender = withStreams([ senderNull, senderNull, senderNull ], () =>
				loop.process(FFMPEG, [ '-nostdin', '-loglevel', 'quiet', '-re', '-f', 'lavfi',
					'-i', 'testsrc2=s=160x96:r=12', '-t', '1.5', '-c:v', 'libx264', '-threads', '1',
					'-preset', 'ultrafast', '-f', 'flv', INPUT ], { PATH: getenv('PATH') },
					() => { senderDone = true; loop.end(); }));
			senderNull?.close();
			let err;
			try {
				assertEq(relay.event(), [ 'starting', 0 ]);
				assertEq(relay.event(), [ 'ffmpeg', 0 ]);
				relay.waitExit();
				relay = null;
				inPipe[1].close();
				inPipe[1] = null;
				if (!srvDone) {
					let timedOut = false;
					let timer = loop.timer(3000, () => { system([ '/bin/kill', '-TERM', '' + srv.pid() ]); timedOut = true; loop.end(); });
					while (!srvDone && !timedOut)
						loop.run();
					timer.cancel();
				}
				let log = (fs.readfile(outPath) || '') + (fs.readfile(errPath) || '');
				assert(index(log, 'localhost') >= 0, 'SNI missing');
				assert(index(log, '0 server accepts that finished') >= 0, 'handshake unexpectedly finished');
				assert(index(log, '/app/game') < 0, 'plaintext leaked');
			}
			catch (e) { err = e; }
			inPipe[1]?.close();
			relay?.stop();
			if (!srvDone) {
				system([ '/bin/kill', '-TERM', '' + srv.pid() ]);
				let timedOut = false;
				let t = loop.timer(2000, () => { timedOut = true; loop.end(); });
				while (!srvDone && !timedOut)
					loop.run();
				t.cancel();
			}
			if (!senderDone) {
				system([ '/bin/kill', '-TERM', '' + sender.pid() ]);
				let timedOut = false;
				let t = loop.timer(2000, () => { timedOut = true; loop.end(); });
				while (!senderDone && !timedOut)
					loop.run();
				t.cancel();
			}
			if (err)
				die(err);
		}
	});
});

t.done();
