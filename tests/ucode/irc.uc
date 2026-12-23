import * as loop from 'uloop';
import { irc } from 'consolelive.irc';
import { serveJSON } from 'consolelive.stream';

loop.init();
let clients, state;
let app = irc('127.0.0.1', ARGV[2], (s, n) => { clients = n; state = s; }, int(ARGV[1]));
app.start();
assert(state == 'ready');
let control = serveJSON(ARGV[0], (data, reply) => {
	reply({ clients, sent: data.text ? app.publish(data.text, data.name) : 0 });
});
loop.signal('SIGTERM', () => loop.end());
loop.run();
app.close();
control.close();
