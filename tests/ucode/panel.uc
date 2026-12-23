// Separate fixture socket only in this test process. The real CGI and RPC
// entry points continue to talk to the application socket.
import * as loop from 'uloop';
import { serveJSON } from 'consolelive.stream';
import { panel } from 'consolelive.panel';
import { settings, fromStatus } from 'consolelive.primary';
import { check, kind, problem } from 'consolelive.core';

loop.init();
let net = fromStatus({up:true, l3_device:'br-lan', 'ipv4-address':[{address:'192.168.88.1',mask:24}]});
let sid = ARGV[3], valid = true, history=[], listener;
let app=panel(settings({enabled:'1',blocked:['ignore']}), net, {
	certificate: () => '0000 ABCD',
	binding: (session, sources) => {
		check(valid && session===sid, sources ? 'ps5_offline':'main_offline');
		return { sources, valid:()=>valid && session===sid, close:()=>{},
			send: (source,text) => {
				if (!valid || session!==sid)
					return false;
				push(history,[source,text]);
				return true;
			} };
	},
	connect: (auth, code, cb) => {
		listener=cb;
		return { begin: ()=>cb.ready(), stop:()=>cb.closed() };
	}
});
function route(data,reply) {
	try { reply({ok:true,...app.route(data)}); }
	catch(e) { reply({ok:false,error:kind(problem(e))}); }
}
let service=serveJSON(ARGV[2],route);
let control=serveJSON(ARGV[0],(data,reply)=>{
	if (data.inject) return route(data.inject,reply);
	if (data.network != null) app.update(data.network ? net:null);
	if (data.valid != null) valid=data.valid;
	if (data.session) sid=data.session;
	if (data.message) listener.emit(data.message,data.id);
	if (data.end) listener.done('ended');
	app.tick();
	reply({history});
});
loop.signal('SIGTERM', ()=>loop.end());
loop.run();
control.close();
service.close();
app.stop();
