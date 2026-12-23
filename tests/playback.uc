#!/usr/bin/ucode
// Offline HTTP-FLV access checks. The peer addresses and TCP writers are synthetic.
import * as fs from 'fs';
import * as io from 'io';
import * as socket from 'socket';
import * as struct from 'struct';
import * as loop from 'uloop';
import { withStreams } from '../root/usr/share/ucode/consolelive/descriptors.uc';
import { url } from '../root/usr/share/ucode/consolelive/core.uc';
import { LIB, withTemp, runCmd, evaluate, waitFor, readLine, assertEq, assertRaises, suite } from './ucode/harness.uc';

const ROUTER = '192.168.50.65';
const SUBNET = '192.168.50.65/26';
const PUBLISHER = '192.168.50.66';
const FIRST = '192.168.50.67';
const SECOND = '192.168.50.68';
const LAST = '192.168.50.126';
const CIDR = '192.168.50.64/26';
const PID = fs.readlink('/proc/self');

function ingest(main, opts) {
	opts ||= {};
	let router = opts.router ?? ROUTER;
	let mask = opts.mask ?? 26;
	let device = opts.device ?? 'eth0';
	let up = opts.up ?? true;
	let net = { up, l3_device: device, 'ipv4-address': [ { address: router, mask } ] };
	let code = `import { settings } from 'consolelive.ingest';
import { stdin } from 'fs';
let input = json(stdin.read('all'));
try { print(sprintf('%J', settings(input.main, input.net))); }
catch (e) { warn(e.message); exit(1); }`;
	return runCmd([ 'ucode', '-L', LIB, '-e', code ], { input: sprintf('%J', { main, net }) });
}

function playbackSource(router, subnet, publisher, receiver, output, scope, limit) {
	let main = { enabled: '1', approved: '1', publisher, pc: receiver, mode: output,
		http_scope: scope, http_limit: '' + limit };
	if (output != 'http' && scope != 'device')
		main.url = 'rtmp://example.invalid/live/test';
	let res = ingest(main, { router, mask: int(split(subnet, '/')[1], 10) });
	if (res.rc !== 0)
		die(res.stderr);
	return json(res.stdout).viewers;
}

function source(opts) {
	opts ||= {};
	return playbackSource(ROUTER, SUBNET, PUBLISHER, opts.receiver ?? '', opts.output ?? 'http',
		opts.scope ?? 'device', opts.limit ?? '8');
}

function launchConfig(mode, opts) {
	opts ||= {};
	return ingest({ enabled: '1', approved: '1', mode, publisher: PUBLISHER, pc: FIRST,
		http_scope: 'subnet', http_limit: '8',
		url: opts.url ?? 'rtmps://example.invalid/live',
		key: opts.key ?? 'example' });
}

let t = suite('playback');

t.test('test_child_launch_keeps_buffered_output_with_parent', () => {
	// Reproduce the pre-fork flush performed by newer uloop.process().
	let result = runCmd([ 'ucode', '-S', '-L', LIB, '-e', `
		import * as fs from 'fs';
		import { withStreams } from 'consolelive.descriptors';
		let sink = fs.open('/dev/null', 'r+');
		fs.stdout.write('parent');
		assert(withStreams([ sink, sink, sink ], () => fs.stdout.flush()));
		fs.stdout.write('-restored');
	` ], { check: true });
	assertEq(result.stdout, 'parent-restored');
});

t.test('test_changed_parent_stops_before_running_ffmpeg', () => {
	let res = runCmd([ 'ucode', LIB + '/consolelive/guard.uc', '' + (int(PID, 10) + 1), 'ffmpeg', '-version' ]);
	assert(res.rc !== 0);
	assertEq(res.stdout, '');
});

t.test('test_rtmp_rejects_query_url_with_separate_key', () => {
	let res = launchConfig('rtmp', { url: 'rtmps://example.invalid/live?auth=1', key: 'secret' });
	assert(res.rc !== 0);
	assert(index(res.stderr, 'address') >= 0);
	let ok = launchConfig('rtmp', { url: 'rtmps://example.invalid/live?auth=1', key: '' });
	assert(ok.rc === 0, ok.stderr);
});

t.test('test_local_mode_does_not_use_saved_platform_destination', () => {
	for (let row in [
		[ 'http', 'http|' ], [ 'studio', 'studio|' ],
		[ 'lan', 'lan|udp://192.168.50.67:12340?pkt_size=1316' ],
		[ 'rtmp', 'rtmp|rtmps://example.invalid/live/example' ]
	]) {
		let res = launchConfig(row[0]);
		assert(res.rc === 0, res.stderr);
		let s = json(res.stdout);
		assertEq(s.mode + '|' + s.url, row[1]);
	}
});

t.test('test_missing_output_never_loads_saved_platform_destination', () => {
	for (let mode in [ '', 'unknown', ' ', 'rtmp http' ]) {
		let res = launchConfig(mode);
		assert(res.rc !== 0);
		assert(index(res.stderr, 'invalid mode') >= 0);
		assertEq(res.stdout, '');
	}
});

t.test('test_ingest_boundaries_before_installing_rules', () => {
	let main = { enabled: '1', approved: '1', publisher: PUBLISHER, mode: 'http', http_scope: 'subnet' };
	for (let net in [
		{ mask: 15 }, { mask: 31 }, { mask: 32 }, { mask: '26/24' },
		{ router: '203.0.113.1' }, { router: '192.168.50.64' },
		{ device: 'lan"' }, { device: 'lo\n' }, { up: false }
	])
		assert(ingest(main, net).rc !== 0);
	for (let edit in [
		{ approved: '0' }, { enabled: '0' }, { publisher: '192.168.50.127' },
		{ publisher: '192.168.50.066' }, { publisher: '192.168.50.66\n' },
		{ publisher: '127.0.0.1' }, { publisher: '::1' }
	])
		assert(ingest({ ...main, ...edit }).rc !== 0);
	for (let row in [
		[ '10.0.0.1', 8, '10.255.255.254', '10.0.0.0/8' ],
		[ '172.16.0.1', 12, '172.31.255.254', '172.16.0.0/12' ],
		[ '192.168.1.1', 30, '192.168.1.2', '192.168.1.0/30' ]
	]) {
		let cfg = json(ingest({ ...main, publisher: row[2] }, { router: row[0], mask: row[1] }).stdout);
		assertEq(cfg.viewers, row[3]);
		assert(!cfg.redirect && !cfg.chat);
	}
});

t.test('test_platform_url_is_checked_without_disclosing_key', () => {
	for (let bad in [
		'rtmp://example.invalid', 'rtmp://example.invalid/?only', 'https://example.invalid/a',
		'rtmp://user@example.invalid/a', 'rtmp://a:65536/b', 'rtmp://a:0/b',
		'rtmp://a/a b', 'rtmp://a/a#b', 'rtmp://a/a\\b', 'rtmp://[bad]/a'
	]) {
		let res = launchConfig('rtmp', { url: bad, key: '' });
		assert(res.rc !== 0, bad);
		assertEq(res.stderr, 'address');
	}
	let valid = launchConfig('rtmp', { url: 'rtmps://[2001:db8::1]:443/live/', key: '/example' });
	assertEq(json(valid.stdout).url, 'rtmps://[2001:db8::1]:443/live/example');
	assert(index(valid.stderr, 'example') < 0);
});

t.test('test_scope_only_from_interface', () => {
	assertEq(source({ scope: 'subnet' }), CIDR);
	assertEq(source({ scope: 'subnet', receiver: '10.0.0.9' }), CIDR);
	assertEq(source({ receiver: FIRST }), FIRST);
	assertEq(source({ output: 'studio' }), '');
	assertEq(source({ output: 'lan', receiver: FIRST }), '');
	for (let scope in [ '', 'all', '0.0.0.0/0', '1', 'subnet\n' ])
		assertRaises(() => source({ scope, receiver: FIRST }));
	for (let target in [ '', ROUTER, CIDR, '192.168.50.129', '0.0.0.0/0', FIRST + '/24' ])
		assertRaises(() => source({ receiver: target }));
	for (let output in [ 'lan', 'studio', 'rtmp' ])
		assertEq(source({ scope: 'subnet', receiver: FIRST, output }), '');
	assertRaises(() => source({ scope: 'subnet', receiver: FIRST, output: 'unknown' }));
	for (let pub in [ '', ROUTER, CIDR, '192.168.50.150' ])
		assertRaises(() => playbackSource(ROUTER, SUBNET, pub, '', 'http', 'subnet', '8'));
});

t.test('test_limits', () => {
	for (let n in [ '1', '8', 32 ])
		assertEq(source({ scope: 'subnet', limit: n }), CIDR);
	for (let lim in [ '0', '33', '01', '-1', '+2', '1.2', '1\n', '', '1e2' ])
		assertRaises(() => source({ scope: 'subnet', limit: lim }));
});

t.test('test_never_use_a_public_or_unrelated_prefix', () => {
	for (let net in [ '0.0.0.0/0', '192.168.50.0/26', '192.168.50.64/31',
		'192.168.50.65/32', '192.168.0.0/15', '::/0' ])
		assertRaises(() => evaluate('ingest', 'ingest.networkRange(...input)', [ ROUTER, net ]));
});

const HEADER = 'FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00';
const ZERO7 = '\x00\x00\x00\x00\x00\x00\x00';

function flvTag(kind, body) {
	let n = length(body);
	return chr(kind) + chr((n >> 16) & 255) + chr((n >> 8) & 255) + chr(n & 255) +
		ZERO7 + body + struct.pack('>I', n + 11);
}

function withPlayback(fn) {
	withTemp(work => {
		let dst = 'rtmps://example.invalid/live/sample';
		let audio = flvTag(8, '\xaf\x00aac');
		let sound = flvTag(8, '\xaf\x01sound');
		let config = flvTag(9, '\x17\x00\x00\x00\x00\x01avc');
		let frame = flvTag(9, '\x17\x01\x00\x00\x00video');
		let script = flvTag(18, 'private');
		let output = work + '/received';
		let stream = work + '/stream';
		let stub = work + '/ffmpeg';
		fs.writefile(stub,
			'#!/bin/sh\ncd "$(dirname "$0")"\ncase " $* " in\n' +
			' *" -listen 1 "*) printf \'%s\\n\' "$@" > args; exec cat stream ;;\n' +
			' *) exec cat > received ;;\nesac\n');
		fs.chmod(stub, 0700);
		let env = { PATH: work + ':' + (getenv('PATH') || '') };
		function runMedia(viewers, limit) {
			let options = { work, router: '127.0.0.2', mode: viewers ? 'http' : 'rtmp',
				viewers: viewers || '', limit: limit ?? 2, url: dst };
			return runCmd([ 'ucode', '-S', '-L', LIB, LIB + '/consolelive/media.uc', PID ],
				{ env, input: sprintf('%J', options) });
		}
		fn({ work, dst, audio, sound, config, frame, script, output, stream, env, runMedia });
	});
}

t.test('test_tls_verification_for_each_publisher', () => {
	let dst = 'rtmps://example.invalid/live/sample';
	for (let monitor in [ true, false ]) {
		let cmd = evaluate('publish', 'publish.command(...input)', [ dst, monitor ]);
		assertEq(cmd[index(cmd, '-tls_verify') + 1], '1');
		assertEq(cmd[index(cmd, '-ca_file') + 1], '/etc/ssl/certs/ca-certificates.crt');
		assertEq(slice(cmd, -3), [ '-f', 'data', dst ]);
	}
});

t.test('test_no_target_without_video', () => {
	withPlayback(p => {
		for (let data in [ p.script, p.audio, p.frame, p.config + p.audio,
			p.config + flvTag(9, '\x17\x01'), flvTag(9, '\x10') ]) {
			fs.writefile(p.stream, HEADER + data);
			assert(p.runMedia().rc !== 0);
			assert(!fs.lstat(p.output));
		}
	});
});

t.test('test_invalid_or_oversize_flv_has_no_playback', () => {
	withPlayback(p => {
		let big = chr(0);
		while (length(big) < (2 << 20) + 1) big += big;
		big = substr(big, 0, (2 << 20) + 1);
		let bigTag = flvTag(8, big);
		for (let data in [ 'bad' + HEADER, HEADER + '\x08\x40\x00\x01' + ZERO7,
			HEADER + substr(p.frame, 0, -4) + '\x00\x00\x00\x00', HEADER + bigTag + bigTag ]) {
			fs.writefile(p.stream, data);
			assert(p.runMedia().rc !== 0);
			assert(!fs.lstat(p.output));
			assert(!fs.lstat(p.work + '/http'));
		}
	});
});

t.test('test_complete_tags_and_early_sound_but_no_scripts', () => {
	withPlayback(p => {
		let clip = p.audio + p.sound + p.config + p.frame;
		fs.writefile(p.stream, HEADER + p.script + clip + p.script + p.sound);
		let res = p.runMedia();
		assert(res.rc === 0, res.stderr);
		assertEq(fs.readfile(p.output), HEADER + clip + p.sound);
		for (let name in [ 'progress', 'http', 'session' ])
			assert(!fs.lstat(p.work + '/' + name));
	});
});

t.test('test_metadata_and_access', () => {
	let title = hexdec(evaluate('flv', 'hexenc(flv.titleTag(input))', '独立标题'));
	assertEq(ord(title, 0), 18);
	let size = (ord(title, 1) << 16) | (ord(title, 2) << 8) | ord(title, 3);
	assertEq(size, length(title) - 15);
	assertEq(struct.unpack('>I', substr(title, -4))[0], length(title) - 4);
	assert(index(title, '\x00\x05title\x02\x00\x0c独立标题') >= 0);
	let peers = [ FIRST, SECOND, LAST, PUBLISHER, ROUTER, '', '192.168.50.127', '192.168.50.64',
		'192.168.50.128', '203.0.113.1', 'fe80::1' ];
	for (let row in [ [ FIRST, 1 ], [ CIDR, 4 ], [ '', 0 ] ]) {
		let want = [];
		for (let i = 0; i < length(peers); i++) push(want, i < row[1]);
		assertEq(evaluate('flv', 'map(input[2], ip => flv.permits(input[0],input[1],ip))',
			[ ROUTER, row[0], peers ]), want);
	}
});

function readExactSock(sock, n) {
	let out = '';
	while (length(out) < n) {
		let ch = sock.recv(n - length(out));
		if (!ch || !length(ch)) break;
		out += ch;
	}
	return out;
}

t.test('test_preallocated_link_video_progress_and_capacity', () => {
	withPlayback(p => {
		runCmd([ 'mkfifo', p.stream ], { check: true });
		let ident = '45476293-0000-466a-bc5e-ffffffffffff';
		fs.writefile(p.work + '/preview-id', ident);
		let pipeFd = io.open(p.stream, io.O_RDWR | io.O_CLOEXEC);
		assert(pipeFd);
		let options = { work: p.work, router: '127.0.0.2', mode: 'http',
			viewers: '127.0.0.1', limit: 2, url: p.dst };
		let optFile = p.work + '/opts.json';
		fs.writefile(optFile, sprintf('%J', options));
		let inFd = io.open(optFile, io.O_RDONLY | io.O_CLOEXEC);
		let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
		loop.init();
		let exited = false;
		let proc = withStreams([ inFd, nullFd, nullFd ], () =>
			loop.process('ucode', [ '-S', '-L', LIB, LIB + '/consolelive/media.uc', PID ],
				p.env, () => { exited = true; loop.end(); }));
		inFd.close();
		nullFd?.close();
		assert(proc);
		let openSocks = [];
		let err;
		try {
			let stats = p.work + '/http';
			waitFor(() => !!fs.lstat(stats) && !!fs.lstat(p.work + '/args'), 4000, 'playback state');
			let fields = split(trim(fs.readfile(stats)), ' ');
			let linkPath = url(fields[0], [ 'http' ]).path;
			assert(index(linkPath, replace(ident, /-/g, '')) >= 0);
			assertEq(slice(fields, 1), [ '0', 'device', '2' ]);
			let args = split(rtrim(fs.readfile(p.work + '/args'), '\n'), '\n');
			assertEq(filter(args, v => index(v, '://') >= 0), [ 'rtmp://127.0.0.2:11935/app' ]);
			assertEq(args[length(args) - 1], 'pipe:1');

			function req(code, method, expected) {
				method ||= 'GET';
				expected = expected ?? true;
				let sock = socket.connect('127.0.0.2', 18080);
				assert(sock, 'connect 18080 failed');
				push(openSocks, sock);
				sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 3, 0 ]);
				let reqPath = expected ? linkPath : '/wrong.flv';
				sock.send(sprintf('%s %s HTTP/1.1\r\nHost: local\r\n\r\n', method, reqPath));
				let statusLine = readLine(sock);
				assert(index(statusLine, sprintf(' %d ', code)) >= 0, 'got: ' + statusLine);
				while (true) {
					let line = readLine(sock);
					if (line == '\r\n' || !length(line))
						break;
				}
				if (code == 200 && method == 'GET') {
					assertEq(readExactSock(sock, length(HEADER)), HEADER);
					return sock;
				}
				assertEq(sock.recv(1) || '', '');
				return null;
			}

			req(503);
			pipeFd.write(HEADER + p.script + p.audio + p.config);
			req(503);
			assert(!fs.lstat(p.work + '/session'));
			pipeFd.write(p.frame);
			waitFor(() => !!fs.lstat(p.work + '/progress'), 4000, 'progress');
			assert(index(fs.readfile(p.work + '/progress'), 'frame=1\n') >= 0);
			req(404, 'GET', false);
			req(404, 'POST', true);
			req(200, 'HEAD', true);
			assertEq(split(trim(fs.readfile(stats)), ' ')[1], '0');
			let first = req(200);
			let second = req(200);
			req(503);
			assertEq(split(trim(fs.readfile(stats)), ' ')[1], '2');
			pipeFd.write(p.sound + p.script + p.frame + p.script + p.sound);
			let expected = p.audio + p.config + p.frame + p.sound;
			assertEq(readExactSock(first, length(expected)), expected);
			assertEq(readExactSock(second, length(expected)), expected);
			first.close();
			waitFor(() => split(trim(fs.readfile(stats)), ' ')[1] == '1', 4000, 'viewer drop');
			req(200);
		}
		catch (e) { err = e; }
		for (let s in openSocks)
			try { s.close(); } catch (_) {}
		if (!exited) {
			system([ '/bin/kill', '-TERM', '' + proc.pid() ]);
			let timer = loop.timer(5000, () => { system([ '/bin/kill', '-KILL', '' + proc.pid() ]); loop.end(); });
			loop.run();
			timer.cancel();
		}
		pipeFd.close();
		if (err)
			die(err);
		for (let name in [ 'progress', 'session', 'http' ])
			assert(!fs.lstat(p.work + '/' + name));
	});
});

t.done();
