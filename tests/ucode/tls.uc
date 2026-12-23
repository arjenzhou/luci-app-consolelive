import * as loop from 'uloop';
import { url } from 'consolelive.core';
import { request } from 'consolelive.http';
import { connect } from 'consolelive.websocket';

loop.init();
let data=[];
function finish(err) {
	print(sprintf('%J', {error:err, data}));
	loop.end();
}
loop.timer(9000,()=>finish('timeout'));
if (ARGV[0]=='https') {
	request(ARGV[1], {'Content-Type':'application/json'},'{}',(error,value)=>{
		if (value)
			push(data,value);
		finish(error);
	}, ARGV[2]);
}
else {
	let ws;
	ws=connect(url(ARGV[1],['wss']),{
		open:()=>assert(ws.send('hello')),
		message:value=>{push(data,value);ws.close();},
		done:finish
	}, ARGV[2]);
}
loop.run();
