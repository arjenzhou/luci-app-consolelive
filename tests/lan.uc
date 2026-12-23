#!/usr/bin/ucode
// Exercise the packaged RTMP listener and HTTP-FLV relay on an isolated Linux LAN.
// Only OpenWrt configuration/device lookup is stubbed. No physical interface, platform,
// account or console is involved. Run with ucode -S tests/lan.uc [--hd] after building.
import * as fs from 'fs';
import * as io from 'io';
import * as socket from 'socket';
import * as struct from 'struct';
import * as loop from 'uloop';
import { withStreams } from '../root/usr/share/ucode/consolelive/descriptors.uc';
import { url } from '../root/usr/share/ucode/consolelive/core.uc';
import { ROOT, withTemp, runCmd, waitFor, assertEq } from './ucode/harness.uc';

const ROUTER = '192.168.77.1';
const PUBLISHER = '192.168.77.2';
const VIEWERS = [
	'192.168.77.3', '192.168.77.4', '192.168.77.5', '192.168.77.6', '192.168.77.7',
	'192.168.77.8', '192.168.77.9', '192.168.77.10', '192.168.77.11'
];
const OUTSIDE = '192.168.77.17';
const PS5 = '192.168.77.14';
const HD = index(ARGV, '--hd') >= 0;
const FF = [ 'ffmpeg', '-nostdin', '-loglevel', 'error', '-xerror' ];
const RUNTIME = 'run';

function run(cmd, data) {
	return runCmd(cmd, { input: data, check: true }).stdout;
}

function network() {
	let pid = fs.readlink('/proc/self');
	let devLines = slice(filter(split(fs.readfile('/proc/net/dev') || '', '\n'), l => index(l, ':') >= 0), 0);
	let ifs = sort(map(devLines, l => trim(split(l, ':')[0])));
	if (pid != '1' || join(',', ifs) != 'lo')
		die('test needs an isolated network and PID namespace');
	run([ 'ip', 'link', 'set', 'lo', 'up' ]);
	for (let host in [ ROUTER, PUBLISHER, ...VIEWERS, OUTSIDE ])
		run([ 'ip', 'address', 'add', host + '/32', 'dev', 'lo' ]);
	run([ 'ip', 'route', 'change', 'table', 'local', 'local', ROUTER, 'dev', 'lo',
		'scope', 'host', 'src', PUBLISHER ]);
	run([ 'nft', '-f', '-' ], `
table inet test_lan {
    chain check {
        type filter hook output priority 0; policy drop;
        ip daddr 192.168.77.1 tcp dport { 11935, 18080 } accept
        ip saddr 192.168.77.1 tcp sport { 6667, 11935, 18080 } accept
        ip daddr 192.168.77.17 tcp dport 1935 accept
        ip daddr 192.168.77.14 tcp sport 1935 accept
        meta nfproto ipv4 counter drop
    }
}
`);
}

function unpack() {
	let bundle = ROOT + '/dist/bundle';
	let pkgs = fs.glob(bundle + '/*.apk') || [];
	assertEq(length(pkgs), 1, 'expected one built APK in dist/bundle');
	let apk = [ getenv('APK') || 'apk', '--keys-dir', bundle + '/keys' ];
	run([ ...apk, 'verify', pkgs[0] ]);
	fs.mkdir('tree');
	run([ ...apk, 'extract', '--destination', 'tree', pkgs[0] ]);
	run([ 'ucode', '-S', ROOT + '/scripts/compliance.uc', '--installed', 'tree' ]);
}

function withPs5Host(fn) {
	let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
	loop.init();
	let exited = false;
	let child = withStreams([ nullFd, nullFd, nullFd ], () =>
		loop.process('unshare', [ '-n', 'sleep', '60' ], { PATH: getenv('PATH') }, () => { exited = true; loop.end(); }));
	nullFd?.close();
	assert(child, 'failed to spawn ps5 namespace');
	let pid = '' + child.pid();
	let err;
	try {
		waitFor(() => fs.readlink('/proc/' + pid + '/ns/net') &&
			fs.readlink('/proc/' + pid + '/ns/net') != fs.readlink('/proc/self/ns/net'), 6000, 'publisher namespace');
		run([ 'ip', 'link', 'add', 'veth0', 'type', 'veth', 'peer', 'name', 'veth1' ]);
		run([ 'ip', 'link', 'set', 'veth1', 'netns', pid ]);
		for (let args in [
			[ 'ip', 'link', 'set', 'lo', 'up' ],
			[ 'ip', 'link', 'set', 'veth1', 'up' ],
			[ 'ip', 'address', 'add', PS5 + '/24', 'dev', 'veth1' ],
			[ 'ip', 'route', 'add', 'default', 'via', ROUTER, 'dev', 'veth1' ]
		])
			run([ 'nsenter', '-t', pid, '-n', ...args ]);
		run([ 'ip', 'link', 'set', 'veth0', 'up' ]);
		run([ 'ip', 'address', 'add', ROUTER + '/24', 'dev', 'veth0' ]);
		fn(pid);
	}
	catch (e) { err = e; }
	if (!exited) {
		system([ '/bin/kill', '-TERM', pid ]);
		let timer = loop.timer(3000, () => { system([ '/bin/kill', '-KILL', pid ]); loop.end(); });
		loop.run();
		timer.cancel();
	}
	runCmd([ 'ip', 'link', 'del', 'veth0' ]);
	if (err)
		die(err);
}

function withService(opts, fn) {
	opts ||= {};
	let script = fs.readfile('tree/usr/libexec/consolelive');
	let config = {
		enabled: '1', approved: '1', publisher: opts.publisher || PUBLISHER, mode: opts.mode || 'http', preview: '1',
		http_scope: 'subnet', http_limit: '8', url: 'rtmp://' + OUTSIDE + ':19998/unused',
		key: 'unused', reuse_link: '1',
		ps5_redirect: opts.redirect ? '1' : '0', ps5_chat: opts.chat ? '1' : '0'
	};
	let net = { up: true, l3_device: opts.device || 'lo',
		'ipv4-address': [ { address: ROUTER, mask: 28 } ] };
	script = replace(script, 'config = load();',
		sprintf('config = settings(%J, %J);', config, net));
	script = replace(replace(script, '/usr/libexec/', './tree/usr/libexec/'), '/var/run/consolelive', RUNTIME);
	fs.writefile('supervisor.uc', script);
	let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
	loop.init();
	let exited = false;
	let proc = withStreams([ nullFd, nullFd, nullFd ], () =>
		loop.process('ucode', [ '-L', fs.realpath('tree/usr/share/ucode'), 'supervisor.uc' ],
			{ PATH: getenv('PATH') }, () => { exited = true; loop.end(); }));
	nullFd?.close();
	assert(proc, 'failed to start supervisor.uc');
	let err;
	try { fn(); }
	catch (e) { err = e; }
	if (!exited) {
		system([ '/bin/kill', '-TERM', '' + proc.pid() ]);
		let timer = loop.timer(8000, () => { system([ '/bin/kill', '-KILL', '' + proc.pid() ]); loop.end(); });
		loop.run();
		timer.cancel();
	}
	if (err)
		die(err);
	let leftover = filter(fs.lsdir(RUNTIME) || [], n => n != '.' && n != '..');
	assert(!length(leftover), 'session files survived a stop: ' + join(',', leftover));
	if (opts.redirect) {
		// procd may respawn this supervisor. Only an explicit stop may release the guard.
		run([ 'nft', 'list', 'chain', 'ip', 'consolelive', 'block_forward' ]);
		run([ 'ucode', '-L', fs.realpath('tree/usr/share/ucode'), '-e',
			"import { removeTable } from 'consolelive.service'; removeTable('consolelive');" ]);
	}
	assert(index(run([ 'nft', 'list', 'tables' ]), 'table ip consolelive') < 0);
}

function status() {
	return split(trim(fs.readfile(RUNTIME + '/http')), ' ');
}

function ready() {
	return !!fs.stat(RUNTIME + '/http') &&
		index(fs.readfile('/proc/net/tcp') || '', ':2E9F 00000000:0000 0A') >= 0;
}

function findChild(parent, suffix) {
	let raw = trim(fs.readfile(sprintf('/proc/%s/task/%s/children', parent, parent)) || '');
	let matches = [];
	for (let pid in filter(split(raw, /[[:space:]]+/), s => length(s) > 0)) {
		let cmd = fs.readfile('/proc/' + pid + '/cmdline') || '';
		for (let arg in split(cmd, chr(0)))
			if (substr(arg, -length(suffix)) == suffix) {
				push(matches, pid);
				break;
			}
	}
	assertEq(length(matches), 1, 'expected 1 child matching ' + suffix + ' under ' + parent);
	return matches[0];
}

function crashPlayback(duringRecovery) {
	let worker = trim(fs.readfile(RUNTIME + '/worker'));
	let rootChildren = filter(split(trim(fs.readfile('/proc/1/task/1/children') || ''), /[[:space:]]+/), s => length(s) > 0);
	assert(fs.readlink('/proc/self') == '1' && index(rootChildren, worker) >= 0);
	let player = findChild(worker, '/media.uc');
	let guard = findChild(player, '/guard.uc');
	let receiver = findChild(guard, 'ffmpeg');
	print('Simulating a playback crash while waiting for a publisher\n');
	system([ '/bin/kill', '-KILL', player ]);
	waitFor(() => !!fs.stat(RUNTIME + '/last_error'), 6000, 'lost playback process');
	waitFor(() => !fs.stat('/proc/' + guard) || index(fs.readfile('/proc/' + guard + '/stat') || '', ') Z ') >= 0,
		6000, 'old guard still running');
	assert(!fs.stat('/proc/' + receiver), 'old listener still running');
	duringRecovery?.();
	waitFor(ready, 6000, 'listener restart');
	assert(findChild(findChild(findChild(worker, '/media.uc'), '/guard.uc'), 'ffmpeg') != receiver);
}

function verifyCrashGuard(pid) {
	// This namespace has no host interface. Even a leaked SYN ends here.
	assert(fs.readlink('/proc/self') == '1' && index(fs.readfile('/proc/net/dev'), 'veth0:') >= 0);
	run([ 'nft', '-f', '-' ], `
table inet safety {
    chain last {
        type filter hook forward priority 15; policy drop;
        iifname "veth0" ip daddr 203.0.113.7 tcp dport 1935 counter drop
    }
}
`);
	run([ 'ip', 'link', 'add', 'testout', 'type', 'veth', 'peer', 'name', 'testdrop' ]);
	for (let name in [ 'testout', 'testdrop' ])
		run([ 'ip', 'link', 'set', name, 'up' ]);
	run([ 'ip', 'address', 'add', '203.0.113.1/24', 'dev', 'testout' ]);
	assert(fs.writefile('/proc/sys/net/ipv4/ip_forward', '1\n'));
	function attempts() {
		let rules = json(run([ 'nft', '-j', 'list', 'chain', 'inet', 'safety', 'last' ])).nftables;
		for (let item in rules)
			for (let expr in item.rule?.expr || [])
				if (exists(expr, 'counter'))
					return expr.counter.packets;
		die('missing forwarding counter');
	}
	function probe(host, port) {
		let source = `import * as sock from 'socket';
let s = sock.create(sock.AF_INET, sock.SOCK_STREAM);
assert(s);
let connected = s.connect({ address: ARGV[0], port: int(ARGV[1]) });
s.close();
exit(connected ? 0 : 1);`;
		return runCmd([ 'nsenter', '-t', pid, '-n', 'timeout', '0.45', 'ucode', '-S', '-e',
			source, host, '' + port ]).rc;
	}
	// Confirm that the fallback counter can see an unguarded synthetic packet.
	assertEq(probe('203.0.113.7', 1935), 124);
	let before = attempts();
	assert(before > 0);
	withService({ mode: 'studio', redirect: true, device: 'veth0', publisher: PS5 }, () => {
		waitFor(ready, 6000, 'studio listener');
		assertEq(probe(ROUTER, 11935), 124, 'direct RTMP accepted as a console broadcast');
		crashPlayback(() => {
			assert(!ready());
			run([ 'nft', 'list', 'chain', 'ip', 'consolelive', 'block_forward' ]);
			assertEq(probe('203.0.113.7', 1935), 1, 'expected the local closed port to refuse the connection');
			assertEq(attempts(), before, 'a packet escaped the redirect during recovery');
		});
	});
	assertEq(attempts(), before);
	print('PS5 direct input rejected and no packets forwarded during studio recovery\n');
}

function blocked(peer, port) {
	let sock = socket.create(socket.AF_INET, socket.SOCK_STREAM | socket.SOCK_NONBLOCK);
	assert(sock && sock.bind({ address: peer, port: 0 }));
	sock.connect({ address: ROUTER, port });
	let poll = socket.poll(250, [ sock, socket.POLLOUT ]);
	let connected = false;
	if (poll && length(poll) && (poll[0][1] & socket.POLLOUT)) {
		let soErr = sock.getopt(socket.SOL_SOCKET, socket.SO_ERROR);
		if (soErr === 0)
			connected = true;
	}
	sock.close();
	assert(!connected, 'unexpectedly accepted source ' + peer + ':' + port);
}

function sample(frequency) {
	let source = HD ? 'testsrc2=size=1920x1080:rate=60' : 'testsrc2=size=320x180:rate=25';
	let encoding = HD
		? [ '-t', '5', '-g', '60', '-threads', '5', '-b:v', '6000k', '-maxrate', '6000k', '-bufsize', '6000k', '-ac', '2', '-b:a', '128k' ]
		: [ '-t', '4', '-g', '20', '-threads', '1' ];
	return run([ ...FF, '-f', 'lavfi', '-i', source, '-f', 'lavfi',
		'-i', sprintf('sine=frequency=%d:sample_rate=48000', frequency), ...encoding,
		'-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'zerolatency',
		'-c:a', 'aac', '-metadata', 'title=private-marker', '-flvflags', 'no_duration_filesize',
		'-f', 'flv', 'pipe:1' ]);
}

function videoFrames(stream) {
	assert(substr(stream, 0, 3) == 'FLV');
	let pos = struct.unpack('>I', substr(stream, 5, 4))[0] + 4;
	let n = length(stream), out = [];
	while (pos < n) {
		let size = (ord(stream, pos + 1) << 16) | (ord(stream, pos + 2) << 8) | ord(stream, pos + 3);
		let end = pos + 11 + size;
		assert(end + 4 <= n, 'truncated FLV tag');
		assertEq(struct.unpack('>I', substr(stream, end, 4))[0], end - pos);
		if (ord(stream, pos) == 9 && ord(stream, pos + 12) == 1)
			push(out, [ pos, substr(stream, pos + 11, end - pos - 11) ]);
		pos = end + 4;
	}
	return out;
}

// Helper script for opening HTTP viewer connections from either router or PS5 namespace.
const VIEWER_HELPER = `
import * as fs from 'fs';
import * as socket from 'socket';
let host = ARGV[0], port = int(ARGV[1], 10), peer = ARGV[2], path = ARGV[3];
let want = int(ARGV[4], 10), outFile = ARGV[5], readyFile = ARGV[6];
let sock = socket.create(socket.AF_INET, socket.SOCK_STREAM);
assert(sock && sock.bind({ address: peer, port: 0 }) && sock.connect({ address: host, port }));
sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 6, 0 ]);
sock.send('GET ' + path + ' HTTP/1.1\\r\\nHost: ' + host + '\\r\\nConnection: close\\r\\n\\r\\n');
let head = '';
while (index(head, '\\r\\n\\r\\n') < 0) {
	let ch = sock.recv(1);
	if (!ch || !length(ch)) break;
	head += ch;
}
let code = int(split(split(head, '\\r\\n')[0], ' ')[1], 10);
assert(code == want, 'expected ' + want + ' got ' + code);
if (readyFile)
	fs.writefile(readyFile, '1');
if (outFile) {
	let fd = fs.open(outFile, 'wb');
	while (true) {
		let chunk = sock.recv(65536);
		if (!chunk || !length(chunk)) break;
		fd.write(chunk);
	}
	fd.close();
}
sock.close();
`;

function checkHttp(peer, path, expected, consolePid) {
	let src = consolePid ? PS5 : peer;
	let cmd = [ 'ucode', '-S', 'viewer_helper.uc', ROUTER, '18080', src, path, '' + expected ];
	if (consolePid)
		cmd = [ 'nsenter', '-t', consolePid, '-n', ...cmd ];
	run(cmd);
}

function consoleChat(ns) {
	let modules = fs.realpath('tree/usr/share/ucode');
	let source = fs.readfile('tree/usr/libexec/consolelive-chat');
	let opts = { enabled: '1', approved: '1', ps5_redirect: '1', ps5_chat: '1', publisher: PS5 };
	fs.writefile('comments.uc',
		replace(replace(source, 'config().main', sprintf('%J', opts)), '/var/run/consolelive', RUNTIME));
	let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
	loop.init();
	let chatDone = false;
	let chat = withStreams([ nullFd, nullFd, nullFd ], () =>
		loop.process('ucode', [ '-L', modules, 'comments.uc' ],
			{ PATH: getenv('PATH'), CONSOLELIVE_NETWORK: ROUTER + '/28', CONSOLELIVE_ADDRESS: ROUTER },
			() => { chatDone = true; loop.end(); }));
	nullFd?.close();
	assert(chat);
	let probeScript = `
import * as socket from 'socket';
let s = socket.connect('203.0.113.7', 6667);
assert(s);
s.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 4, 0 ]);
s.send('NICK console\\r\\nJOIN #local\\r\\n');
let buf = '';
while (true) {
	let ch = s.recv(1);
	if (!ch || !length(ch)) break;
	buf += ch;
	if (ch == '\\n') {
		if (index(buf, ' PRIVMSG ') >= 0) {
			print(trim(buf), '\\n');
			break;
		}
		buf = '';
	}
}
s.close();
`;
	fs.writefile('irc_probe.uc', probeScript);
	let err;
	try {
		let readyFile = RUNTIME + '/irc';
		waitFor(() => fs.readfile(readyFile) == 'ready 0\n', 6000, 'packaged PS5 chat listener');
		let pOut = fs.pipe();
		let pNull = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
		let probeDone = false;
		let probeCmd = [ ...ns, 'ucode', '-S', 'irc_probe.uc' ];
		let probeProc = withStreams([ pNull, pOut[1], pNull ], () =>
			loop.process(probeCmd[0], slice(probeCmd, 1), { PATH: getenv('PATH') },
				() => { probeDone = true; loop.end(); }));
		pOut[1].close(); pNull?.close();
		waitFor(() => fs.readfile(readyFile) == 'ready 1\n', 6000, 'simulated console join');
		run([ 'ucode', '-L', modules, '-e', `
import * as fs from 'fs';
import { binding, fingerprint } from 'consolelive.primary';
let id = trim(fs.readfile('run/session'));
let output = binding(id, ['bili'], () => fingerprint(id), 'run/ps5.sock');
assert(output.send('bili', 'local test'));
output.close();
` ]);
		let line = pOut[0].read('all') || '';
		pOut[0].close();
		if (!probeDone) {
			let timer = loop.timer(4000, () => { system([ '/bin/kill', '-TERM', '' + probeProc.pid() ]); loop.end(); });
			loop.run();
			timer.cancel();
		}
		assert(index(line, ' PRIVMSG #local :local test') >= 0, 'got: ' + line);
		waitFor(() => fs.readfile(readyFile) == 'ready 0\n', 6000, 'simulated console leave');
		// The IRC count and delivery flag are published in separate atomic writes.
		waitFor(() => match(fs.readfile(RUNTIME + '/chat') || '', / 0\n$/), 3000, 'delivery flag cleared');
		assert(!fs.stat(RUNTIME + '/comments'));
	}
	catch (e) { err = e; }
	if (!chatDone) {
		system([ '/bin/kill', '-TERM', '' + chat.pid() ]);
		let timer = loop.timer(5000, () => { system([ '/bin/kill', '-KILL', '' + chat.pid() ]); loop.end(); });
		loop.run();
		timer.cancel();
	}
	if (err)
		die(err);
	assert(!fs.stat(RUNTIME + '/ps5.sock'));
}

function toggleChat(ns) {
	let modules = fs.realpath('tree/usr/share/ucode');
	let worker = fs.readfile(RUNTIME + '/worker');
	let checkPort = [ 'nft', 'get', 'element', 'ip', 'consolelive', 'ps5_chat_ports', '{ 6667 }' ];
	run(checkPort);
	for (let enabled in [ 0, 1, 1 ]) {
		run([ 'ucode', '-L', modules, '-e',
			sprintf("import { syncChat } from 'consolelive.ingest'; assert(syncChat(%d));", enabled) ]);
		let present = runCmd(checkPort).rc === 0;
		assertEq(present, !!enabled, 'PS5 chat rule did not follow saved setting');
		assertEq(fs.readfile(RUNTIME + '/worker'), worker);
	}
	consoleChat(ns);
	print('PS5 chat toggled and received during playback with eight connected viewers\n');
}

function broadcast(path, frequency, consolePid) {
	let stream = sample(frequency);
	assert(index(stream, 'private-marker') >= 0);
	let frames = videoFrames(stream);
	let keyframes = [];
	for (let f in frames)
		if (substr(f[1], 0, 2) == '\x17\x01')
			push(keyframes, f[0]);
	assertEq(keyframes[0], frames[0][0]);
	let splitPos = keyframes[1];

	checkHttp(VIEWERS[0], path, 503, consolePid);
	checkHttp(VIEWERS[0], '/live/not-the-link.flv', 404, consolePid);

	let ns = consolePid ? [ 'nsenter', '-t', consolePid, '-n' ] : [];
	let endpoint = consolePid ? '203.0.113.7:1935' : (ROUTER + ':11935');
	// The HD source models a live broadcast. A multi-megabyte burst can make
	// the publisher reset its RTMP connection with unread control messages.
	// Keep the smaller fixture unpaced to exercise bursts as well.
	let senderCmd = [ ...ns, ...FF, ...(HD ? [ '-re' ] : []), '-analyzeduration', '100000', '-probesize', '32768',
		'-f', 'flv', '-i', 'pipe:0', '-c', 'copy', '-flush_packets', '1', '-f', 'flv',
		'rtmp://' + endpoint + '/app/consolelive' ];

	let inPipe = fs.pipe();
	let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
	loop.init();
	let senderDone = false, senderCode = null;
	let sender = withStreams([ inPipe[0], nullFd, nullFd ], () =>
		loop.process(senderCmd[0], slice(senderCmd, 1), { PATH: getenv('PATH') },
			c => { senderDone = true; senderCode = c; loop.end(); }));
	inPipe[0].close();
	nullFd?.close();
	assert(sender);

	let viewerProcs = [];
	let err;
	try {
		assertEq(inPipe[1].write(substr(stream, 0, splitPos)), splitPos, 'initial media write');
		inPipe[1].flush();
		waitFor(() => !!fs.stat(RUNTIME + '/progress'), 6000, 'first keyframe');
		let session = fs.readfile(RUNTIME + '/session');

		for (let i = 0; i < 8; i++) {
			let outFile = sprintf('viewer-%d.flv', i);
			let rdyFile = sprintf('viewer-%d.rdy', i);
			fs.unlink(outFile); fs.unlink(rdyFile);
			let src = consolePid ? PS5 : VIEWERS[i];
			let cmd = [ ...ns, 'ucode', '-S', 'viewer_helper.uc', ROUTER, '18080', src, path, '200', outFile, rdyFile ];
			let vNull = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
			let vItem = { done: false, code: null, outFile, rdyFile };
			vItem.proc = withStreams([ vNull, vNull, vNull ], () =>
				loop.process(cmd[0], slice(cmd, 1), { PATH: getenv('PATH') },
					c => { vItem.done = true; vItem.code = c; loop.end(); }));
			vNull?.close();
			push(viewerProcs, vItem);
		}
		waitFor(() => {
			for (let v in viewerProcs)
				if (!fs.stat(v.rdyFile)) return false;
			return true;
		}, 6000, '8 viewers connected');
		waitFor(() => join(',', slice(status(), 1)) == '8,subnet,8', 6000, 'viewer count');
		checkHttp(VIEWERS[8], path, 503, consolePid);
		if (consolePid) {
			toggleChat(ns);
			assertEq(fs.readfile(RUNTIME + '/session'), session);
		}

		assertEq(inPipe[1].write(substr(stream, splitPos)), length(stream) - splitPos, 'remaining media write');
		inPipe[1].flush();
		inPipe[1].close();
		inPipe[1] = null;

		let t0 = clock(true)[0];
		while (clock(true)[0] - t0 < 12) {
			let allDone = senderDone;
			for (let v in viewerProcs)
				if (!v.done) allDone = false;
			if (allDone) break;
			let timer = loop.timer(250, () => loop.end());
			loop.run();
			timer.cancel();
		}
		assertEq(senderCode, 0, 'sender failed');
		let media = fs.readfile(viewerProcs[0].outFile);
		for (let v in viewerProcs) {
			assertEq(v.code, 0, 'viewer failed');
			assert(fs.readfile(v.outFile) === media, 'viewer received different media: ' + v.outFile);
		}
		assert(substr(media, 0, 3) == 'FLV' && index(media, 'private-marker') < 0);
		let expectedFrames = map(filter(frames, f => f[0] >= splitPos), f => f[1]);
		let actualFrames = map(videoFrames(media), f => f[1]);
		assertEq(length(actualFrames), length(expectedFrames), 'video frame count');
		for (let i = 0; i < length(expectedFrames); i++)
			assert(actualFrames[i] === expectedFrames[i], 'altered video frame ' + i);
		let hashes = filter(split(rtrim(run([ ...FF, '-f', 'flv', '-i', 'pipe:0', '-map', '0:v', '-map', '0:a',
			'-f', 'streamhash', '-hash', 'sha256', '-' ], media), '\n'), '\n'), l => length(l) > 0);
		assertEq(length(hashes), 2);
		waitFor(() => !fs.stat(RUNTIME + '/session'), 6000, 'viewer shutdown');
		assert(!fs.stat(RUNTIME + '/progress'));
		print('8 viewers received the same ', length(media), ' bytes of decodable video and audio\n');
		return [ session, hashes ];
	}
	catch (e) { err = e; }
	inPipe[1]?.close();
	if (!senderDone) system([ '/bin/kill', '-TERM', '' + sender.pid() ]);
	for (let v in viewerProcs)
		if (!v.done) system([ '/bin/kill', '-TERM', '' + v.proc.pid() ]);
	if (err)
		die(err);
}

function check() {
	network();
	unpack();
	fs.writefile('viewer_helper.uc', VIEWER_HELPER);
	withService({}, () => {
		waitFor(ready, 6000, 'listener');
		let linkUrl = status()[0];
		let link = url(linkUrl, [ 'http' ]);
		assert(link.host == ROUTER && link.port == 18080);
		blocked(VIEWERS[0], 11935);
		blocked(OUTSIDE, 18080);
		let first = broadcast(link.path, 760);
		waitFor(ready, 6000, 'reconnect');
		crashPlayback();
		assertEq(status(), [ linkUrl, '0', 'subnet', '8' ]);
		let second = broadcast(link.path, 990);
		assert(first[0] != second[0] && first[1][1] != second[1][1]);
		waitFor(ready, 6000, 'restart after second session');
	});
	withPs5Host(pid => {
		verifyCrashGuard(pid);
		withService({ redirect: true, device: 'veth0', publisher: PS5, chat: true }, () => {
			waitFor(ready, 6000, 'listener with PS5 redirect');
			let rules = run([ 'nft', 'list', 'chain', 'ip', 'consolelive', 'redirect_ps5' ]);
			assert(index(rules, 'iifname "veth0"') >= 0 && index(rules, 'ip saddr ' + PS5) >= 0);
			assert(index(rules, 'tcp dport 1935') >= 0 && index(rules, 'redirect to :11935') >= 0);
			assert(index(rules, 'tcp dport @ps5_chat_ports') >= 0 && index(rules, 'redirect to :6667') >= 0);
			let fwd = run([ 'nft', 'list', 'chain', 'ip', 'consolelive', 'block_forward' ]);
			assert(index(fwd, 'iifname "veth0"') >= 0 && index(fwd, 'ip saddr ' + PS5) >= 0);
			assert(index(fwd, 'tcp dport 1935') >= 0 && index(fwd, 'reject with tcp reset') >= 0);
			assert(index(fwd, 'tcp dport @ps5_chat_ports') >= 0 && index(fwd, 'reject with tcp reset') >= 0);
			let protect = run([ 'nft', 'list', 'chain', 'ip', 'consolelive', 'protect' ]);
			assert(index(protect, 'tcp dport @ps5_chat_ports') >= 0 && index(protect, 'drop') >= 0);
			broadcast(url(status()[0], [ 'http' ]).path, 680, pid);
			assertEq(run([ 'nft', 'list', 'chain', 'ip', 'consolelive', 'redirect_ps5' ]), rules);
			waitFor(ready, 6000, 'listener after PS5 redirect probe');
		});
	});
	let nftJson = json(run([ 'nft', '-j', 'list', 'chain', 'inet', 'test_lan', 'check' ])).nftables;
	let counts = [];
	for (let item in nftJson)
		for (let expr in item.rule?.expr || [])
			if (exists(expr, 'counter'))
				push(counts, expr.counter.packets);
	assertEq(counts, [ 0 ], 'unexpected traffic outside the two test services');
	print('LAN isolation, access, capacity, link reuse, session cleanup and restart passed\n');
}

// Entry point: re-exec inside isolated user/network/mount/PID namespace unless --isolated.
let isolated = index(ARGV, '--isolated') >= 0;
let allowed = isolated ? (HD ? 2 : 1) : (HD ? 1 : 0);
if (length(ARGV) != allowed) {
	warn('usage: ucode -S tests/lan.uc [--hd]\n');
	exit(2);
}
if (!isolated) {
	let self = fs.realpath(sourcepath(0));
	let path = (getenv('PATH') || '') + ':/usr/sbin:/sbin';
	let cmd = [ 'env', 'PATH=' + path, 'unshare', '-Urnmpf', '--mount-proc', '--kill-child',
		'ucode', '-S', self, '--isolated' ];
	if (HD) push(cmd, '--hd');
	exit(system(cmd));
}
withTemp(folder => {
	assert(fs.chdir(folder));
	check();
});
