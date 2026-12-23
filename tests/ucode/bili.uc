import * as loop from 'uloop';
import { compact, parameters } from 'consolelive.core';
import { grant, connect } from 'consolelive.room';
import { MEMBER, ROOM, OAUTH } from 'consolelive.platforms';
import { session, packet, comment } from 'consolelive.bili';

loop.init();
let auth=grant({room:'115',client:'client',secret:'sample',redirect:'https://example.invalid/oauth'});
let state=parameters(split(auth.login,'?')[1]).state, test=ARGV[0];
let link='https://example.invalid/oauth?state='+state+'&code=sample';
function invalid(input) {
	let failed;
	try { auth.callback(input); } catch (_) { failed=true; }
	assert(failed);
}
invalid(replace(link,'example','other'));
invalid(link+'&code=other');
invalid(replace(link,state,'other'));
let code=auth.callback(link);
assert(code=='sample');
invalid(link);
let remote, grantState, delivered=[], started, ended, sent=[], checked=0, visited=[];
function fetch(location, headers, body, done) {
	push(visited,location);
	if (index(location,OAUTH)==0)
		return done(null,{code:0,data:{access_token:'access',expires_in:3600}});
	assert(headers['Access-Token']=='access' && index(location,MEMBER+ROOM)==0);
	if (location==MEMBER+ROOM+'info') {
		checked++;
		if (test=='refused')
			return done('http:403');
		return done(null,{code:0,data:{room_id:test=='room'?113:115,is_streaming:true,is_banned:false}});
	}
	if (location==MEMBER+ROOM+'ws-heartbeat') {
		assert(body=='conn_id=connection');
		return done(null,{code:0,data:{}});
	}
	assert(location==MEMBER+ROOM+'ws-start');
	return done(null,{code:0,data:{conn_id:'connection',websocket_info:{
		auth_body:'test',wss_link:['wss://test.bilibili.com/sub']}}});
}
function dial(server,events) {
	assert(server.host=='test.bilibili.com');
	remote=events;
	return {send:data=>{push(sent,data);return true;},close:()=>{}};
}
let app=connect(auth,code,{
	ready:()=>{started=true;},
	emit:(text,id)=>push(delivered,[text,id]),
	done:reason=>{ended=reason;}
},{request:fetch,listen:(data,events)=>{grantState=events;return session(data,events,dial);}});
app.begin();
if (test=='room' || test=='refused')
	assert(!remote && ended==(test=='room'?'wrong_room':'permission'));
else {
	assert(remote);
	remote.open();
	assert(sent[0]==packet(7,'test'));
	let event=packet(5,compact({cmd:'OPEN_LIVEROOM_DM',data:{room_id:115,msg:'新',msg_id:'1',uname:'hidden'}}));
	remote.message(event);
	assert(!length(delivered));
	remote.message(packet(8,compact({code:test=='deny'?1:0})));
	if (test=='deny')
		assert(!started && ended=='permission');
	else {
		assert(started);
		let beat=false;
		grantState.heartbeat('connection',()=>{beat=true;});
		assert(beat && checked==2);
		remote.message(event);
		assert(compact(delivered)=='[["新","1"]]');
		remote.message(packet(5,compact({cmd:'OPEN_LIVEROOM_INTERACTION_END',data:{conn_id:'old'}})));
		assert(!ended);
		remote.message(packet(5,compact({cmd:'OPEN_LIVEROOM_LIVE_END',data:{room_id:115}})));
		assert(ended=='ended');
	}
}
app.stop();
let data={room_id:115,msg:'text',msg_id:'123',uname:'not retained'};
let item=comment({cmd:'LIVE_OPEN_PLATFORM_DM',data},'115','project',true);
assert(item.text=='text' && !item.uname);
assert(!comment({cmd:'LIVE_OPEN_PLATFORM_DM',data:{...data,dm_type:1}},'115','project',true));
assert(!comment({cmd:'LIVE_OPEN_PLATFORM_DM',data},'116','project',true));
print('OK');
