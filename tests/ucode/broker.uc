// Isolated guest fixture. Does not contact a platform, and can only return
// a destination on the guest's loopback interface.
import * as fs from 'fs';
import * as loop from 'uloop';
import { listen } from 'consolelive.stream';
import { check, compact } from 'consolelive.core';

loop.init();
let id, calls=[], ended=false;
const path = ARGV[0];
let server=listen('127.0.0.1', 18087, peer=>{
	let raw='';
	peer.callbacks.data=chunk=>{
		raw+=chunk;
		check(length(raw)<4096);
		let pos=index(raw,'\r\n\r\n');
		if (pos<0)
			return;
		let headers=substr(raw,0,pos);
		check(index(headers,'POST /v1/router HTTP/1.1\r\n')==0);
		check(index(headers,'Authorization: Bearer abcdef0123456789abcdef0123456789')>=0);
		let size=int(match(headers,/Content-Length: ([0-9]+)/)?.[1]);
		if (length(raw)<pos+4+size)
			return;
		let data=json(substr(raw,pos+4));
		if (data.op=='open') {
			check(!id && data.kind=='external' && data.service_ref=='0123456789abcdef01234567');
			id=data.id;
		}
		check(id && data.id===id);
		let result={ok:true,id};
		switch (data.op) {
		case 'open': result.state='waiting'; break;
		case 'poll':
			result.state='ready';
			result.result={room_id:'42',push_url:'rtmp://127.0.0.1:19004/live/demo'};
			break;
		case 'keep':
			check(data.room_id=='42' && !ended);
			result.state='live';
			break;
		case 'close':
			check(data.room_id=='42');
			ended=true;
			result.state='ended';
			break;
		default: die('invalid');
		}
		push(calls,data.op);
		fs.writefile(path,join(' ',calls));
		let body=compact(result);
		peer.end('HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ' + length(body) +
			'\r\nConnection: close\r\n\r\n' + body);
	};
});
loop.signal('SIGTERM',()=>loop.end());
loop.run();
server.close();
