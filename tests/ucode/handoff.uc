// Only run in a newly created network namespace. No connection leaves lo.
import * as fs from 'fs';
import * as io from 'io';
import * as loop from 'uloop';
import { LiveCompanion } from '../../companion/douyin.uc';
import { withStreams } from '../../root/usr/share/ucode/consolelive/descriptors.uc';
import { withTemp, freePort, waitFor, runCmd, assertEq } from './harness.uc';

const HOST = '192.168.88.1';
let devices = filter(split(fs.readfile('/proc/net/dev'), '\n'), s => index(s, ':') >= 0);
assert(length(devices) == 1 && index(devices[0], 'lo:') >= 0);
runCmd([ 'ip', 'link', 'set', 'lo', 'up' ], { check: true });
runCmd([ 'ip', 'address', 'add', HOST + '/32', 'dev', 'lo' ], { check: true });
loop.init();

function probe(cert, key, reply, expected, transmitted) {
	let port = freePort(), pipe = io.pipe(), log = fs.mkstemp();
	let empty = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
	let active = {};
	function launch(streams, cmd) {
		let child;
		child = withStreams(streams, () => loop.process(cmd[0], slice(cmd, 1), { PATH: getenv('PATH') }, () => {
			delete active[child.pid()];
			if (!length(keys(active)))
				loop.end();
		}));
		assert(child);
		active[child.pid()] = true;
	}
	launch([ pipe[0], log, empty ], [ 'openssl', 's_server', '-quiet', '-naccept', '1',
		'-accept', HOST + ':' + port, '-cert', cert, '-key', key ]);
	pipe[0].close();
	let hex = sprintf('0158A8C0:%04X 00000000:0000 0A', port);
	waitFor(() => index(fs.readfile('/proc/net/tcp') || '', hex) >= 0, 4000, 'local TLS server');
	if (reply)
		launch([ empty, pipe[1], empty ], [ 'ucode', '-S', '-e', 'sleep(250); print(ARGV[0]);', reply ]);
	let link = LiveCompanion(HOST, port, '115', replace(sprintf('%43s', ''), / /g, 'x'), { cafile: cert });
	let ok = true, start = clock(true)[0];
	try { link.heartbeat(); }
	catch (_) { ok = false; }
	let elapsed = clock(true)[0] - start;
	pipe[1].close();
	let deadline = loop.timer(2000, () => {
		for (let pid in keys(active))
			system([ '/bin/kill', '-KILL', pid ]);
	});
	loop.run();
	deadline.cancel();
	empty.close();
	assert(log.seek(0));
	let raw = log.read('all') || '';
	log.close();
	assertEq(ok, expected);
	assertEq(link.last > 0, expected);
	if (transmitted)
		assert(index(raw, 'POST /cgi-bin/livepanel-feed HTTP/1.1') == 0 && index(raw, '"mac"') >= 0);
	else
		assertEq(raw, '');
	assert(elapsed < (reply ? 5 : 10), 'TLS worker failed to exit within its deadline');
}

withTemp(tmp => {
	let cert = tmp + '/test.crt', key = tmp + '/test.key';
	for (let ip in [ HOST, '192.168.88.2' ]) {
		runCmd([ 'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj',
			'/CN=mock.invalid', '-addext', 'subjectAltName=IP:' + ip, '-keyout', key, '-out', cert ], { check: true });
		let ok = 'HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{"ok":true}';
		probe(cert, key, ok, ip == HOST, ip == HOST);
		if (ip == HOST) {
			probe(cert, key, 'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n6\r\n{"ok":\r\n5\r\ntrue}\r\n0\r\n\r\n', true, true);
			probe(cert, key, replace(ok, '200', '201'), false, true);
			probe(cert, key, 'HTTP/1.1 200 OK\r\nContent-Length: 513\r\n\r\n', false, true);
			probe(cert, key, null, false, true);
		}
	}
});
print('OK\n');
