import { project, connect } from 'consolelive.room';
import { millis } from 'consolelive.core';
import { md5 } from 'digest';
const test=ARGV[0];
const auth=project({app_id:'123',access_key:'client',access_secret:'secret',identity:'identity',room:'115'});
let ready, listener, finish, stopped, result, calls=[], late;
let data = { game_info:{game_id:'own'}, anchor_info:{room_id:test=='wrong_room'?116:115},
	websocket_info:{auth_body:'sample',wss_link:['wss://local.biliapi.com/sub']} };
function fetch(url, headers, body, reply) {
	assert(index(url,'https://live-open.biliapi.com/v2/app/')==0);
	let name=pop(split(url,'/')), fields=json(body);
	push(calls,name);
	assert(headers['x-bili-signature-version']=='1.0' && headers['x-bili-content-md5']==md5(body));
	assert(!headers['Access-Token']);
	if (name=='start') {
		assert(fields.code=='identity' && fields.app_id===123);
		late=()=>reply(null,{code:test=='denied'?403:0,data});
		if (test!='delayed')
			late();
	}
	else {
		assert(fields.game_id=='own');
		assert(name=='heartbeat'||name=='end');
		if (name=='end') assert(fields.app_id===123);
		reply(null,{code:test=='close_failed' && name=='end'?1:0});
	}
}
let app=connect(auth,null,{
	ready:()=>{ready=true;},
	emit:()=>{},
	done:error=>{ finish=error; },
	closed:error=>{ stopped=true; result=error; }
},{ request:fetch, listen:(ticket, cb)=>{
	assert(ticket.project && ticket.conn=='own' && ticket.room=='115');
	listener=cb;
	cb.ready();
	return {close:()=>{}};
}});
app.begin();
assert(auth.code==null);
if (test=='delayed') {
	app.stop();
	assert(!stopped);
	late();
	assert(!ready && stopped && join(',',calls)=='start,end');
}
else if (test=='denied')
	assert(!ready && finish=='permission' && join(',',calls)=='start');
else if (test=='wrong_room')
	assert(!ready && finish=='wrong_room' && stopped && join(',',calls)=='start,end');
else {
	assert(ready);
	let beat=false;
	listener.heartbeat('own',()=>{beat=true;});
	assert(beat);
	if (test=='expired') {
		auth.deadline=millis()-1;
		let expired;
		try { listener.valid(); } catch (e) { expired=e.message; }
		assert(expired=='expired');
		listener.done(expired);
	}
	app.stop();
	app.stop();
	assert(stopped && join(',',calls)=='start,heartbeat,end');
	assert(result===(test=='close_failed'?'close_failed':null));
}
print('OK');
