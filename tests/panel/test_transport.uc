#!/usr/bin/ucode
// Native RTMP envelopes, AMF commands and destination approval.
import * as struct from 'struct';
import { evaluate, assertEq, assertRaises, suite } from '../ucode/harness.uc';

let t = suite('panel:transport');

t.test('test_output_url', () => {
	let valid = { url: 'rtmps://live.example.org/app', key: 'key' };
	assertEq(evaluate('video', 'video.target(input).path', valid), '/app/key');
	for (let address in [
		'rtmp://live.example.org/app/key', 'udp://224.0.0.1/app', 'file:///file',
		'rtmps://user:pass@host/path', 'rtmps://host/path#fragment',
		'rtmps://host/path?sig=invalid', 'rtmps://host/path\nbad',
		'rtmps://127.0.0.1/app', 'rtmps://host:11945/live'
	])
		assertRaises(() => evaluate('video', 'video.target(input)', { ...valid, url: address }));
	assertEq(evaluate('video', 'video.target(input).scheme',
		{ url: 'rtmp://live.example.org/live/k', plain: true }), 'rtmp');
});

t.test('test_original_application_and_query_preserved', () => {
	for (let row in [
		[ 'live/key', 'live' ], [ 'live/sub/key', 'live/sub' ], [ 'ondemand/folder/item', 'ondemand' ]
	]) {
		let targetUrl = 'rtmps://stream.example:9443/' + row[0] + '?token=sample';
		let parts = evaluate('rtmp video', 'rtmp.paths(video.target({url:input}))', targetUrl);
		assertEq(parts.tcUrl, 'rtmps://stream.example:9443/' + row[1]);
		assertEq(parts.name, substr(row[0], length(row[1]) + 1) + '?token=sample');
	}
});

t.test('test_amf_and_split_chunks_with_extended_timestamp', () => {
	let payload = 'm';
	while (length(payload) < 8448) payload += payload;
	payload = substr(payload, 0, 8448);
	let output = evaluate('rtmp', `(() => {
		let raw='', out=[];
		let sender=rtmp.chunks(data=>{raw+=data;return true;},()=>{});
		sender.command(0,['publish',5,null,{ok:true,session:'demo'}]);
		sender.send(9,1,0x12345678,input);
		sender.setup();
		sender.send(8,2,12,input);
		let receiver=rtmp.chunks(()=>true,(rec,data)=>push(out,[rec.type,rec.id,rec.time,data]));
		for (let i=0;i<length(raw);i+=7) receiver.feed(substr(raw,i,7));
		return out;
	})()`, payload);
	assertEq(output, [
		[ 20, 0, 0, [ 'publish', 5, null, { ok: true, session: 'demo' } ] ],
		[ 9, 1, 0x12345678, payload ],
		[ 8, 2, 12, payload ]
	]);
});

t.test('test_truncated_amf_and_limits', () => {
	let a12 = '';
	for (let i = 0; i < 12; i++) a12 += '\x03\x00\x01a';
	for (let raw in [
		'\x02\x00\x04abc',
		'\x00',
		'\x0a' + struct.pack('>I', 1025),
		a12 + '\x05',
		'\x0c' + struct.pack('>I', 5000)
	])
		assertRaises(() => evaluate('rtmp', 'rtmp.decode(hexdec(input))', hexenc(raw)), 'protocol');
});

t.done();
