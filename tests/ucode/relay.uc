import * as fs from 'fs';
import * as loop from 'uloop';
import { relay } from 'consolelive.video';
import { url } from 'consolelive.core';

let opts=json(fs.stdin.read('all'));
loop.init();
let app;
app=relay({host:'127.0.0.1', device:'lo'}, opts.sender, url(opts.destination, ['rtmp','rtmps']), state=>{
	print(sprintf('%J\n', [state,app.bytes]));
	fs.stdout.flush();
	if (!app.active)
		loop.end();
}, {ca:opts.ca});
loop.signal('SIGTERM', ()=>app.stop());
loop.timer(25000, ()=>app.stop());
app.start();
loop.run();
