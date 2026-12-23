import * as fs from 'fs';
import * as loop from 'uloop';
import { sha256 } from 'digest';
import { millis, compact, atomic } from 'consolelive.core';
import { provider } from 'consolelive.platforms';
import { official } from 'consolelive.chat';
import { bridge, publisher } from 'consolelive.comments';

const work = ARGV[0], sid = '12345678-1234-1234-1234-123456789abc';
const opts = { bili_chat: '1', ext_chat: '1', blocked: 'spam，禁词', ps5_names: '1' };
let screen = [], mirrored = [];
let irc = { publish: (text, name) => { push(screen, [text, name]); return 1; } };
function make(names) {
	let app = bridge(work, { ...opts, ps5_names: names }, irc, payload => push(mirrored, payload));
	app.reset(publisher(work));
	return app;
}
loop.init();
let app = make('1');
let one = { op: 'comment', text: ' 欢迎\n朋友 ', id: 'hello', display_name: '春 风' };
assert(app.ingest(one).state == 'waiting');
assert(!length(screen));
fs.writefile(work + '/worker', fs.readlink('/proc/self'));
fs.writefile(work + '/session', sid);
fs.writefile(work + '/progress', 'frame=1');
app.reset(sid);
assert(app.ingest({op:'heartbeat'}).ps5_names);
assert(app.ingest(one).accepted);
assert(!app.ingest(one).accepted);
assert(!app.ingest({...one, id: 'bad', text: 'ＳＰＡＭ'}).accepted);
assert(screen[0][0] == '欢迎 朋友' && screen[0][1] == '春 风');
assert(index(compact(mirrored), '春 风') == -1);
let cache = work + '/comments';
assert(index(fs.readfile(cache), '春 风') == -1);
assert(index(fs.readfile(work + '/chat'), '春 风') == -1);
assert(app.ingest({...one, id:'other', display_name:'含禁词'}).accepted);
assert(!screen[1][1]);
app.tick(millis()+90001);
assert(!fs.access(cache));
assert(app.ingest(one).accepted);
app.ingest({op:'end'});
assert(!fs.access(cache));
assert(app.ingest(one).accepted);
app.reset(sid);
assert(!fs.access(cache));
app = make('0');
assert(!app.ingest({op:'heartbeat'}).ps5_names);
assert(app.ingest(one).accepted);
assert(!screen[length(screen)-1][1]);
app.notify('ready');
app.emit('官方', 'hello');
assert(app.feed.count() == 2);
app.tick(millis()+91000);
assert(app.feed.count() == 1 && app.feed.rows()[0].text == '官方');
assert(app.ingest(one).accepted);
app.notify('permission');
assert(app.feed.count() == 1 && app.feed.rows()[0].text == '欢迎 朋友');
app.ingest({op:'end'});
assert(index(fs.readfile(work + '/chat'), 'permission ') == 0 && !fs.access(cache));
mirrored = [];
app.notify('ready');
for (let n in [0, 1, 31, 61, 91])
	app.tick(millis()+n*1000);
assert(length(mirrored)==4);
for (let event in mirrored)
	assert(event.origin=='account' && event.op=='heartbeat');
screen = [];
app.panel({ session: sha256(sid), source: 'bili', text: '消息' });
app.panel({ session: 'old', source: 'bili', text: 'stale' });
app.panel({ session: sha256(sid), source: 'douyin', text: '禁词' });
assert(length(screen) == 1 && screen[0][0] == '消息');
fs.writefile(work + '/session', replace(sid, 'a', 'b'));
app.emit('旧消息', 'x');
assert(!app.ingest(one).accepted && !fs.access(cache) && length(screen) == 1);
fs.writefile(work + '/session', sid);

let main = { enabled:'1', approved:'1', publisher:'192.168.1.20', bili_chat:'1', bili_profile:'room' };
let room = { '.type':'target', kind:'bili', bili_client:'client', bili_secret:'sample', redirect:'https://login.invalid/cb' };
let settings = {main,room}, status, received = [], calls = [], cb;
let hooks = {
	config: () => settings,
	dispatch: (req, reply) => {
		push(calls, req.op);
		assert(req.op == 'chat');
		reply(null, {room:'11', conn:'one', info:{wss_link:['wss://local.bilibili.com/chat'], auth_body:'dummy'}});
	},
	session: (ticket, callbacks) => {
		cb = callbacks;
		assert(ticket.room == '11' && ticket.conn == 'one');
		cb.ready();
		return { close: () => {} };
	}
};
function start() {
	return official(work, 'room', sid, { notify: state => { status=state; }, emit: text => push(received,text) }, hooks);
}
for (let key in keys(main)) {
	settings.main = {...main};
	delete settings.main[key];
	start().close();
	assert(status=='config' && !length(calls));
}
settings.main=main;
start().close();
assert(status=='login' && !length(calls));
let grant = provider(work, 'room', room);
let file = work + '/oauth-room.json';
assert(atomic(file,compact({binding:grant.binding, access_token:'sample', refresh_token:'dummy',
	expires:time()+7200,session:'grant'})));
let service=start();
assert(status=='ready');
cb.valid();
cb.emit('test');
assert(received[0]=='test');
fs.unlink(file);
let denied;
try { cb.valid(); } catch (e) { denied=e.message; }
assert(denied=='login');
cb.done('http:403');
assert(status=='permission' && length(calls)==1);
service.close();
print('OK');
