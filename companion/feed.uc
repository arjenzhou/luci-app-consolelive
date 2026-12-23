#!/usr/bin/ucode
// One synchronous host handoff. Wait for the TLS child to exit before returning.
import * as fs from 'fs';
import * as loop from 'uloop';
import { request } from 'consolelive.http';

let body = fs.stdin.read(4097);
if (!body || length(body) > 4096 || length(ARGV) != 3)
	exit(1);
let accepted = false;
loop.init();
request('https://' + ARGV[0] + ':' + ARGV[1] + '/cgi-bin/livepanel-feed',
	{ 'Content-Type': 'application/json' }, body, (error, reply, status) => {
		accepted = !error && status === 200 && reply?.ok === true;
	}, ARGV[2], { maxBody: 512, closed: () => loop.end() });
loop.run();
exit(accepted ? 0 : 1);
