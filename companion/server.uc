#!/usr/bin/ucode
// Optional, single-owner callback service. Run behind an HTTPS reverse proxy.
import * as loop from 'uloop';
import { Jobs, isSecret, startServer } from './server_lib.uc';

let auth = {
	'/v1/router': getenv('ROUTER_KEY') || '',
	'/v1/app': getenv('APP_KEY') || '',
	'/v1/grant': getenv('GRANT_KEY') || '',
	'/bili/live': getenv('BILI_SECRET') || ''
};

let seen = {}, bad = !auth['/v1/router'];
for (let path, val in auth) {
	if (!length(val))
		continue;
	if (seen[val])
		bad = true;
	seen[val] = true;
	if (substr(path, 0, 4) == '/v1/' && !isSecret(val))
		bad = true;
}
if (bad) {
	warn('Use independent random keys. ROUTER_KEY is required.\n');
	exit(1);
}

let port = int(getenv('PORT') || '17866', 10);
loop.init();
let jobs = Jobs(length(auth['/v1/app']) > 0);
let server = startServer('127.0.0.1', port, jobs, auth);
loop.signal('SIGTERM', () => loop.end());
loop.signal('SIGINT', () => loop.end());
loop.run();
server.close();
