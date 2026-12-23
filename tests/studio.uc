#!/usr/bin/ucode
// Offline specifications for target switching and platform sessions.
import * as digest from 'digest';
import { compact, hmac, parameters, url } from '../root/usr/share/ucode/consolelive/core.uc';
import { withTemp, evaluate, exercise, assertEq, suite } from './ucode/harness.uc';

let t = suite('studio');

t.test('test_signature_and_grant_state', () => {
	let s70 = replace(sprintf('%70s', ''), / /g, 's');
	for (let body in [ '{}', '{"文本":"消息"}' ]) {
		for (let key in [ 'private', s70 ]) {
			let headers = evaluate('platforms', "platforms.signed('app', ...input)", [ key, body ]);
			assertEq(headers['x-bili-content-md5'], digest.md5(body));
			assertEq(headers['x-bili-signature-version'], '2.0');
			assertEq(headers['x-bili-signature-method'], 'HMAC-SHA256');
			assertEq(headers['x-bili-accesskeyid'], 'app');
			let biliKeys = sort(filter(keys(headers), k => substr(k, 0, 7) == 'x-bili-'));
			let canonical = join('\n', map(biliKeys, k => k + ':' + headers[k]));
			assertEq(headers.Authorization, hmac(key, canonical));
		}
	}
});

t.test('test_grant_links_and_account_binding', () => {
	let app = { bili_client: 'app', bili_secret: 'private', redirect: 'https://callback.invalid/bili/oauth' };
	let pair = evaluate('platforms', `(() => {
		let p=platforms.provider('', 'one', input);
		return [p.links('random'),p.binding];
	})()`, app);
	let links = pair[0], binding = pair[1];
	assertEq(parameters(url(links[0], [ 'https' ]).query).gourl, app.redirect);
	assert(index(links[1], 'state=random') >= 0);
	let expected = compact([ app.bili_client, app.bili_secret, app.redirect ]);
	assertEq(binding, digest.sha256(expected));
});

t.test('test_output_progress_and_classification', () => {
	assertEq(evaluate('publish', 'map(input, s=>publish.classify(s))', [
		'TLS handshake failure', 'Unauthorized', 'getaddrinfo failed',
		'connection refused', 'unknown protocol', 'invalid data', 'timed out'
	]), [ 'tls', 'rejected', 'dns', 'refused', 'ffmpeg', 'codec', 'timeout' ]);
	assertEq(evaluate('publish', `(() => {
		let summary={};
		return map(input, s=>publish.advanced(summary,s));
	})()`, [
		{ frame: '5' }, { frame: '5' }, { frame: '6' }, { out_time_us: '30000' },
		{ total_size: '12345' }, { total_size: '12346' }, { total_size: '12346' }, { total_size: 'N/A' }
	]), [ true, false, true, true, false, true, false, false ]);
});

for (let caseName in [
	'foreign', 'changed', 'duplicate',
	'cancel', 'pause', 'lost', 'refused',
	'normal', 'orphan', 'stop_lost',
	'direct', 'temporary',
	'once', 'mobile',
	'storage'
]) {
	t.test('scenario_' + caseName, () => {
		withTemp(work => {
			assertEq(exercise('studio.uc', { args: [ work, caseName ] }), 'OK\n');
		});
	});
}

t.done();
