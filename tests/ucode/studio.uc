// Simulate platform responses but use the actual studio and target state machines.
import * as fs from 'fs';
import * as loop from 'uloop';
import { compact, atomic, millis, readObject, uuid } from 'consolelive.core';
import { studio } from 'consolelive.studio';
import { target } from 'consolelive.target';
import { perform } from 'consolelive.operations';

loop.init();
const work = ARGV[0];
const url = 'rtmps://example.invalid/live/private';
const bili = { kind:'bili', enabled:'1', bili_client:'app', bili_secret:'private',
	redirect:'https://callback.invalid/bili/oauth', biz_code:'game', area:'9' };
const ref = '0123456789abcdef01234567', key = '0123456789abcdef0123456789abcdef';
const external = { enabled:'1', kind:'external', broker:'http://127.0.0.1:18087',
	broker_key:key, service_ref:ref };
const main = { enabled:'1', approved:'1', publisher:'192.168.2.7', mode:'studio' };
let online=true, calls=[], sent=[], room, respond, starts=0, ends=0, opened, paused;
let failure, endState, changed=false, saved, retained;
function expect(reason, fn) {
	let error;
	try { fn(); } catch (e) { error=e.message; }
	assert(error === reason, 'expected ' + reason + ', got ' + error);
}
function dispatch(req, done) {
	push(calls, req);
	let op=req.op, args=req.args;
	if (op=='broker') {
		if (args.op=='open') {
			opened=args;
			return done(null, {state:'waiting'});
		}
		if (args.op=='poll')
			return done(null,{state:'ready',result:{room_id:'42',push_url:url}});
		if (args.op=='keep')
			return done(null,{state:'live',device_age:0});
		if (args.op=='close') {
			ends++;
			return done(null,{state:endState || 'ended'});
		}
	}
	if (op=='room') {
		let current={...room};
		if (changed && saved)
			current.is_streaming=true;
		return done(null,current);
	}
	if (op=='grant') {
		saved=args.id;
		return done(null,'https://grant.invalid/ready');
	}
	if (op=='start') {
		starts++;
		let record=readObject(work+'/owned-'+req.name+'.json');
		assert(record.pending && record.id===saved && record.open_id==room.open_id);
		assert(!record.live_key && !record.push_url);
		respond=() => done(failure, failure ? null : {live_key:'close-token',push_url:url});
		if (!paused)
			respond();
		return;
	}
	if (op=='end') {
		ends++;
		assert(args.record.live_key=='close-token' && args.record.open_id==room.open_id);
		retained=args.record;
		return done(endState);
	}
	die('unexpected');
}
function output(source, where, title, cb) {
	let writer; writer = {address:where, last:millis(), first:0, progress:cb.progress,
		stop:()=>{ writer.stopped=true; cb.done(); }, fail:cb.done};
	push(sent,writer);
	return writer;
}
function create(mode) {
	let app=studio({work,mode:mode || 'studio', redirect:true}, dispatch);
	app.source={online:()=>online, session:uuid(), kbps:()=>400};
	app.output=output;
	return app;
}
function attach(app,name,options) {
	let item=target(app,name,options,dispatch);
	app.targets[name]=item;
	if (item.account)
		assert(atomic(item.account.path,compact({binding:item.account.binding,session:'session',
			expires:time()+7200,access_token:'token',refresh_token:'refresh'})));
	return item;
}
function approve(item) {
	assert(item.challenge?.kind=='grant');
	assert(item.command('show').link=='https://grant.invalid/ready');
	expect('callback',()=>item.command('submit',compact({third_live_uuid:'other',open_id:room.open_id,live_token:'ok'})));
	item.command('submit',compact({third_live_uuid:item.challenge.id,open_id:room.open_id,live_token:'ok'}));
	loop.timer(15,()=>loop.end());
	loop.run();
}
room = { room_id:123, open_id:'owner', is_banned:false, is_streaming:false };
let app=create();
function platform(test) {
	let one=attach(app,'one',bili);
	if (test=='foreign') room.is_streaming=true;
	if (test=='changed') changed=true;
	if (test=='lost') failure='network';
	if (test=='refused') failure='platform:401';
	if (test=='pause') paused=true;
	if (test=='duplicate') {
		let other=attach(app,'other',bili);
		other.room='123';
		other.state='starting';
	}
	one.step();
	if (test=='foreign') {
		assert(one.failure=='already_live' && starts==0 && !one.owned);
		return;
	}
	if (test=='cancel') {
		one.pause();
		one.step();
		assert(!one.challenge && starts==0 && ends==0);
		return;
	}
	approve(one);
	if (test=='changed' || test=='duplicate') {
		assert(one.failure==test && starts==0 && ends==0);
		return;
	}
	assert(starts==1);
	if (test=='lost') {
		assert(one.pending && one.failure=='unknown_start');
		let reloaded=attach(create(),'one',bili);
		assert(reloaded.pending && !reloaded.owned);
		expect('unknown_start',()=>reloaded.command('start'));
		reloaded.step();
		assert(ends==0 && starts==1 && fs.access(reloaded.journal));
		reloaded.command('ack');
		assert(!fs.access(reloaded.journal) && !reloaded.wanted);
		return;
	}
	if (test=='refused') {
		assert(one.failure=='platform:401' && !one.pending && !one.owned && !fs.access(one.journal));
		assert(one.view().code==401);
		return;
	}
	if (test=='pause') {
		one.pause();
		respond();
		one.step();
		assert(ends==1 && !one.owned && !length(sent));
		return;
	}
	assert(one.owned && fs.access(one.journal));
	assert((fs.stat(one.journal).mode & 0777)==0600);
	assert(index(fs.readfile(one.journal),'private')==-1);
	if (test=='orphan') {
		let foreign=attach(create(),'one',{...bili,biz_code:'other'});
		foreign.step();
		assert(foreign.setup=='orphan' && ends==0 && fs.access(foreign.journal));
		one=attach(create(),'one',bili);
		assert(one.ending);
		one.step();
		assert(ends==1 && !one.owned && !fs.access(one.journal));
		return;
	}
	one.step();
	assert(length(sent)==1 && one.state=='connecting');
	sent[0].progress();
	assert(one.view().state=='sending');
	let summary=compact(app.report());
	for (let secret in ['close-token','refresh','private','session-token',url])
		assert(index(summary,secret)==-1);
	online=false;
	app.lost();
	one.step();
	assert(one.state=='grace' && ends==0);
	online=true;
	app.connected();
	one.step();
	assert(length(sent)==2 && starts==1);
	endState='network';
	one.pause();
	one.step();
	assert(one.owned && ends==1 && fs.access(one.journal) && one.failure=='close_failed');
	one.step();
	assert(ends==1);
	endState=null;
	one.command('retry');
	one.step();
	assert(!one.owned && !fs.access(one.journal) && ends==2 && retained.id===saved);
}

let test=ARGV[1];
if (index(['foreign','changed','duplicate','lost','refused','pause','cancel','orphan','normal'],test)>=0) {
	platform(test);
	print('OK\n');
	exit(0);
}

function direct() {
	let first={ '.type':'target',kind:'rtmp',enabled:'1',url };
	let second={...first, enabled:'0', url:url+'2'};
	app.reconcile({main,first,second});
	let a=app.targets.first, b=app.targets.second;
	a.step();
	a.output.progress();
	assert(a.state=='sending');
	expect('stale',()=>app.command({action:'only',profile:'second',revision:'old'}));
	app.command({action:'only',profile:'second',revision:b.revision});
	b.step();
	assert(a.output && b.state=='connecting');
	b.output.progress();
	assert(!a.output && !a.wanted && b.state=='sending');
	b.output.fail('disconnect');
	assert(b.state=='retry' && b.retry>millis());
	b.retry=0;
	b.step();
	b.output.progress();
	app.reconcile({main,first:{...first,label:'new'},second});
	a.step();
	app.reconcile({main,first:{...first,label:'new'},second});
	assert(a!==app.targets.first && b===app.targets.second && b.state=='sending');
	assert(index(compact(app.report()),'private')<0);
	b.output.fail('rejected');
	assert(b.state=='error' && b.blocked);
	b.command('retry');
	b.step();
	assert(b.output);
	let duplicate=attach(app,'dup',second);
	duplicate.command('start');
	duplicate.step();
	assert(duplicate.failure=='duplicate');
}
function temporary() {
	online=false;
	let t=attach(app,'tmp',{kind:'temporary'});
	expect('no_input',()=>t.command('only'));
	t.command('stage',url);
	assert(t.expires>millis());
	online=true;
	app.connected();
	online=false;
	app.lost();
	assert(!t.temp);
	online=true;
	app.connected();
	t.step();
	assert(t.state=='no_address');
	t.command('stage',url);
	t.step();
	assert(t.output && t.view().staged);
	online=false;
	app.lost();
	t.step();
	assert(!t.temp && !t.output);
	t.command('stage',url);
	t.expires=1;
	t.step();
	assert(t.blocked && !t.temp && t.view().error=='expired');
}
function once() {
	let local=create('http');
	let req={action:'broadcast',profile:ref,revision:local.source.session,value:compact({approved:true,port:18087,key})};
	expect('stale',()=>local.command({...req,revision:'old'}));
	expect('config',()=>local.command({...req,value:compact({approved:false,port:18087,key})}));
	let rev=local.command(req).revision;
	expect('busy',()=>local.command(req));
	let t=local.targets[local.once];
	t.step();
	assert(t.owned && opened.fields.service_ref===ref && opened.fields.kind=='external');
	for (let event in calls)
		if (event.args.op!='open')
			assert(!event.args.fields?.service_ref);
	t.step();
	t.output.progress();
	let data=local.report();
	assert(data.once.revision===rev && data.once.state=='sending' && !data.active && !length(data.targets));
	assert(index(compact(data),key)<0 && index(compact(data),url)<0);
	expect('stale',()=>local.command({action:'end_broadcast',profile:ref,revision:'bad'}));
	local.command({action:'end_broadcast',profile:ref,revision:rev});
	endState='closing';
	t.step();
	assert(t.owned && fs.access(t.journal));
	for (let status in ['denied','uncertain','closing']) {
		t.command('retry');
		endState=status;
		t.step();
		assert(t.owned && fs.access(t.journal));
	}
	t.command('retry');
	endState='ended';
	t.step();
	assert(!t.owned && !fs.access(t.journal));
	t.step();
	local.report();
	t.step();
	local.report();
	assert(!local.once && !fs.access(work+'/studio'));
}
function mobile() {
	let remote=attach(app,'remote',{...external,broker:'https://remote.invalid'});
	assert(remote.setup=='broker_config');
	let m=attach(app,'mobile',{...external,kind:'douyin',service_ref:''});
	m.step();
	assert(m.owned && opened.fields.kind=='douyin');
	m.step();
	m.output.progress();
	app.grace=0;
	online=false;
	app.lost();
	m.step();
	assert(ends==1 && !m.owned);
}
function storage() {
	let t=attach(app,'local',external);
	t.journal=work+'/missing/owned.json';
	t.step();
	assert(t.failure=='storage' && !length(calls) && !t.owned);
	let b=attach(app,'site',bili);
	b.journal=work+'/missing/site.json';
	b.step();
	approve(b);
	assert(b.failure=='storage' && !starts && !b.owned);
}
function stopLost() {
	let b=attach(app,'one',bili);
	function fetch(location) {
		if (index(location,'endLive')>=0)
			die('network');
		return {code:0,data:room};
	}
	let record={open_id:'owner',room_id:'123',id:uuid(),live_key:'fake'};
	let req={work,op:'end',options:bili,name:'one',args:{record}};
	perform(req,fetch);
	room.is_streaming=true;
	expect('network',()=>perform(req,fetch));
	room.is_streaming=false;
	room.open_id='other';
	expect('network',()=>perform(req,fetch));
}
switch (test) {
case 'direct': direct(); break;
case 'temporary': temporary(); break;
case 'once': once(); break;
case 'mobile': mobile(); break;
case 'storage': storage(); break;
case 'stop_lost': stopLost(); break;
default: exit(1);
}
print('OK\n');
