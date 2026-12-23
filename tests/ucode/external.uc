import * as loop from 'uloop';
import { external } from 'consolelive.comments';
import { serveJSON } from 'consolelive.stream';
loop.init();
let requests = [];
let server = external(ARGV[2], data => {
	push(requests, data);
	return { ok: true };
}, int(ARGV[1]));
let control = serveJSON(ARGV[0], (_, reply) => reply(requests));
loop.signal('SIGTERM', () => loop.end());
loop.run();
server.close();
control.close();
