#!/usr/bin/ucode
// Open Live project lifecycle and the installed HTTPS certificate.
import * as fs from 'fs';
import * as digest from 'digest';
import { withTemp, runCmd, evaluate, exercise, assertEq, assertRaises, suite } from '../ucode/harness.uc';

function displayFingerprint(path) {
	return evaluate('primary', 'primary.certificate(input)', path);
}

const INPUT = { app_id: '123', access_key: 'client', access_secret: 'secret', identity: 'identity', room: '115' };

let t = suite('panel:project');

t.test('test_project_fields_and_fixed_origins', () => {
	let valid = evaluate('room', 'room.project(input)', INPUT);
	assert(valid.project);
	assertEq(valid.room, '115');
	for (let bad in [
		{ app_id: 123 }, { app_id: '9223372036854775808' }, { identity: '' },
		{ access_key: 'bad\r\n' }, { access_secret: '  ' }, { room: '0001' }
	])
		assertRaises(() => evaluate('room', 'room.project(input)', { ...INPUT, ...bad }));
	for (let addr in [
		'ws://hello.bilibili.com/sub', 'wss://bad.example.com/sub',
		'wss://x.biliapi.com@example.org/sub', 'wss://x.bilibili.com:12345/x',
		'wss://notbilibili.com/sub'
	])
		assertRaises(() => evaluate('bili', "bili.ticket({auth_body:'x',wss_link:[input]},'115','id',true)", addr));
});

t.test('test_project_flow', () => {
	for (let caseName in [ 'normal', 'wrong_room', 'delayed', 'expired', 'close_failed', 'denied' ])
		assertEq(exercise('project.uc', { args: [ caseName ] }), 'OK');
});

t.test('test_cert_pin_only_and_no_symlink', () => {
	withTemp(root => {
		let cert = root + '/c', priv = root + '/p';
		runCmd([ 'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
			'-subj', '/CN=local.invalid', '-keyout', priv, '-out', cert ], { check: true });
		let der = runCmd([ 'openssl', 'x509', '-in', cert, '-outform', 'DER' ], { check: true }).stdout;
		let hash = uc(substr(digest.sha256(der), 0, 32));
		assertEq(replace(displayFingerprint(cert), / /g, ''), hash);
		fs.writefile(cert, der);
		assertEq(replace(displayFingerprint(cert), / /g, ''), hash);
		let link = root + '/alias';
		fs.symlink(cert, link);
		for (let f in [ link, priv, root + '/missing' ])
			assertRaises(() => displayFingerprint(f), 'certificate');
	});
});

t.done();
