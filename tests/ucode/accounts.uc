// Real token files and account state machines, with deterministic responses.
import * as loop from 'uloop';
import * as fs from 'fs';
import { compact, parameters, atomic } from 'consolelive.core';
import { provider, OAUTH, MEMBER, ROOM, JSON_TYPE, FORM } from 'consolelive.platforms';
import { accounts, prune, liveSummary } from 'consolelive.accounts';
import { perform } from 'consolelive.operations';
import { challenge } from 'consolelive.challenge';

const path = ARGV[0];
const bili = { '.type': 'target', kind: 'bili', bili_client: 'a', bili_secret: 'b',
	redirect: 'https://account.invalid/bili/oauth', expected_room: '331', area:'9', biz_code:'game' };
const mobile = { '.type': 'target', kind:'douyin', label:'手机', broker:'https://account.invalid', broker_key:'12345678901234567890123456789012' };
const web = { dy_client:'website', dy_secret:'web_secret', dy_redirect:'https://account.invalid/douyin/oauth' };
const access = { access_token:'access-sample', refresh_token:'refresh-sample', expires_in:7200 };
const room = { open_id:'host-1', room_id:331, title:'房间', is_streaming:false, is_banned:false };
let count=0, details, previous, denied=false;
function expect(reason, fn) {
	let failure;
	try { fn(); } catch (e) { failure=e.message; }
	assert(failure===reason, 'expected ' + reason + ', got ' + failure);
}
function fields(url) { return parameters(split(url, '?')[1]); }
function fetch(url, headers, body) {
	count++;
	previous={url,headers,body};
	if (index(url, OAUTH) == 0) {
		assert(headers['Content-Type'] == FORM && fields(url).client_secret == bili.bili_secret);
		assert(fields(url).code == 'ok' || fields(url).refresh_token == access.refresh_token);
		return { code:0, data:access };
	}
	if (index(url, MEMBER) == 0) {
		assert(headers['Access-Token'] == access.access_token);
		if (url == MEMBER + ROOM + 'info')
			return { code:0, data: room };
		if (url == MEMBER + '/arcopen/fn/user/account/info')
			return denied ? {code:403} : {code:0,data:{openid:'host-1',name:'主播'}};
		if (url == MEMBER + ROOM + 'ws-heartbeat') {
			assert(headers['Content-Type'] == JSON_TYPE && json(body).conn_id == 'test');
			return {code:0,data:{}};
		}
	}
	if (index(url, 'https://open.douyin.com/oauth/') == 0) {
		assert(headers['Content-Type'] == FORM && index(url, '?') < 0);
		let form = parameters(body);
		if (index(url, '/userinfo/') >= 0)
			return {data:{error_code:'0',open_id:details.open_id,nickname:'用户'}};
		assert(form.client_key=='website');
		if (form.grant_type == 'authorization_code')
			assert(form.client_secret=='web_secret' && form.code=='a+b%');
		else
			assert(form.grant_type=='refresh_token' && form.refresh_token==access.refresh_token && !form.client_secret);
		return {data:details};
	}
	die('unexpected');
}
function resetWeb() {
	details={...access, error_code:'0',expires_in:'7200',scope:'user_info',open_id:'subject'};
}
function webGrant() {
	let login=provider(path, '', web, true, fetch);
	let address=login.links('same')[0], info=fields(address);
	assert(info.scope=='user_info' && info.redirect_uri===web.dy_redirect);
	assert(index(address,'web_secret') < 0);
	let prefix=web.dy_redirect + '?state=same&code=';
	assert(login.callback(prefix+'a%2Bb%25','same')=='a+b%');
	for (let bad in [prefix+'c&code=x',prefix+'x&state=same',prefix+'%GG',prefix+'%00',
		replace(prefix,'same','foreign')+'c',replace(prefix,'account.invalid','else.invalid')+'c'])
		expect('callback',()=>login.callback(bad,'same'));
	expect('denied',()=>login.callback(prefix+'c&error=access_denied','same'));
	resetWeb();
	login.signIn('a+b%');
	assert(login.authorized() && login.stored().nickname=='用户');
	assert((fs.stat(login.path).mode & 0777)==0600);
	let saved=login.stored();
	saved.expires=time()+90;
	assert(atomic(login.path,compact(saved)));
	details.refresh_token='rotated';
	login.refresh();
	assert(login.stored().refresh_token=='rotated' && login.session()===saved.session);
	assert(atomic(login.path,compact(saved)));
	details.open_id='other';
	expect('changed',()=>login.refresh());
	assert(login.stored().open_id=='subject');
	login.logout();
	assert(!fs.access(login.path));
	for (let pair in [ ['scope','other','permission'],['expires_in','0','response'],['error_code','8','oauth:8'] ]) {
		resetWeb();
		details[pair[0]]=pair[1];
		expect(pair[2],()=>login.signIn('a+b%'));
		assert(!fs.access(login.path));
	}
}
function roomGrant() {
	let grant=provider(path, 'bili', bili, false, fetch);
	denied=true;
	grant.signIn('ok');
	assert(grant.authorized() && !grant.stored().nickname);
	denied=false;
	grant.identify();
	assert(grant.stored().nickname=='主播');
	assert(grant.room().room_id==331);
	let other=provider(path,'bili',{...bili,expected_room:'999'},false,fetch);
	expect('wrong_room',()=>other.room());
	assert(!provider(path,'bili',{...bili,bili_client:'changed'}).authorized());
	let request={work:path,name:'bili',options:bili,op:'beat',args:{session:grant.session(),conn:'test'}};
	perform(request,fetch);
	request.args.session='stale';
	expect('login',()=>perform(request,fetch));
	let saved=grant.stored();
	saved.expires=time()+150;
	assert(atomic(grant.path,compact(saved)));
	grant.refresh();
	assert(fields(previous.url).refresh_token===access.refresh_token);
	assert(grant.session()===saved.session && grant.authorized());
	prune(path,{main:{},bili});
	assert(grant.authorized());
	fs.writefile(path+'/owned-bili.json','{}');
	prune(path,{main:{}});
	assert(grant.authorized());
	fs.unlink(path+'/owned-bili.json');
	prune(path,{main:{}});
	assert(!fs.access(grant.path));
}

function sessions() {
	loop.init();
	let suspend, reply, ops = [];
	function dispatch(req, done) {
		push(ops,req.op);
		if (req.op != 'broker') {
			let result=perform(req,fetch);
			done(null,result);
			return;
		}
		switch (req.args.op) {
		case 'device': done(null,{state:'available',seen:0,supports_login:true}); break;
		case 'open': done(null,{state:'waiting'}); break;
		case 'poll': suspend=req.args.id; reply=done; break;
		case 'discard': done(null,{}); break;
		default: die('unexpected');
		}
	}
	let service=accounts(path,{main:{...web,dy_broker:mobile.broker,dy_broker_key:mobile.broker_key}, bili, mobile},dispatch);
	function row(id) { return filter(service.list(), r=>r.profile == id)[0]; }
	function send(id,action,value,revision) {
		return service.command({profile:id,action,value,revision:revision || row(id).revision});
	}
	service.start();
	let b='target:bili', m='target:mobile', w='douyin_web';
	assert(length(service.list())==3 && !length(ops));
	let old=row(b).revision;
	send(b,'login');
	assert(row(b).state=='pending' && !row(b).link);
	expect('stale',()=>send(b,'show','',old));
	expect('busy',()=>send(b,'inspect'));
	let state=fields(send(b,'show').desktop).state;
	expect('callback',()=>send(b,'submit',bili.redirect+'?code=a&state=wrong'));
	assert(row(b).state=='pending');
	send(b,'cancel');
	assert(row(b).state=='idle' && !row(b).error);
	expect('expired',()=>send(b,'show'));
	expect('action',()=>send(b,'start'));
	send(b,'login');
	state=fields(send(b,'show').link).state;
	send(b,'submit',bili.redirect+'?code=ok&state='+state);
	loop.timer(20,()=>loop.end());
	loop.run();
	assert(row(b).authorized && row(b).nickname=='主播');
	send(b,'inspect');
	assert(row(b).room=='331' && row(b).platform=='offline');
	assert(index(compact(service.list()),'access-sample')<0);
	send(b,'forget');
	assert(!row(b).authorized && !row(b).room);
	send(b,'login');
	send(b,'submit',bili.redirect+'?error=denied&state='+fields(send(b,'show').link).state);
	assert(row(b).error=='denied');
	resetWeb();
	send(w,'login');
	assert(send(w,'show').automatic);
	reply(null,{state:'ready',result:{state:suspend,code:'a+b%'}});
	assert(row(w).authorized && row(w).nickname=='用户' && !row(w).room);
	send(w,'forget');
	send(w,'login');
	reply(null,{state:'denied'});
	assert(!row(w).authorized && row(w).error=='denied');
	send(m,'inspect');
	assert(row(m).supports_login && row(m).device_age==0);
	send(m,'login');
	reply(null,{state:'ready',result:{authorized:true}});
	assert(row(m).confirmed_at>0 && !row(m).authorized);
	send(m,'login');
	reply(null,{state:'denied'});
	assert(!row(m).confirmed_at && row(m).error=='denied');
	send(m,'login');
	send(m,'cancel');
	reply(null,{state:'ready',result:{authorized:true}});
	assert(row(m).state=='idle' && !row(m).confirmed_at);
	let test=liveSummary({kind:'bili', state:'grant', revision:'parent',login_revision:'child',owned:true});
	assert(test.locked && test.revision=='parent.child');
	let expiry;
	let flow=challenge({kind:'oauth',id:'one',done:reason=>{expiry=reason;}});
	flow.begin();
	flow.until=1;
	expect('expired',()=>flow.show());
	flow.cancel();
	assert(expiry=='cancelled');
	service.close();
}

switch (ARGV[1]) {
case 'web': webGrant(); break;
case 'bili': roomGrant(); break;
case 'sessions': sessions(); break;
default: exit(1);
}
print('OK');
