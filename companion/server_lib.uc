// Optional, single-owner callback service. Run behind an HTTPS reverse proxy.
// Router and device identities have separate bearer secrets. All jobs and callback
// data are memory-only. There is no upload, proxy, or endpoint to fetch a URL.
import * as digest from 'digest';
import * as socket from 'socket';
import * as loop from 'uloop';
import { compact, equal, parameters, url } from '../root/usr/share/ucode/consolelive/core.uc';
import { clean } from '../root/usr/share/ucode/consolelive/text.uc';

export const PENDING = 320;
export const LEASE = 90;
export const RETAIN = 900;
export const MAX_JOBS = 64;
const WEB_GRANTS = [ 'oauth', 'douyin_web' ];
const ID_RE = /^([a-f0-9]{48}|[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12})$/;

export function isSecret(value) {
	return type(value) == 'string' && length(value) >= 32 && length(value) <= 256 &&
		index(value, chr(0)) < 0 && !match(value, /[^A-Za-z0-9._~-]/);
};

export function refuse(status) {
	die('REFUSED:' + (status || 400));
};

export function refusedStatus(e) {
	let msg = type(e) == 'object' ? e.message : '' + e;
	if (substr(msg, 0, 8) == 'REFUSED:')
		return int(substr(msg, 8), 10);
	return null;
};

function need(ok, status) {
	if (!ok)
		refuse(status || 400);
}

function nowSec() {
	let t = clock(true);
	return t[0] + t[1] / 1000000000.0;
}

function text(data, key, maximum, optional) {
	let value = exists(data, key) ? data[key] : '';
	need(type(value) == 'string' && (optional || length(value) > 0) && length(value) <= (maximum ?? 256));
	need(index(value, chr(0)) < 0 && !match(value, /[^!-~]/));
	return value;
}

// Labels and titles use the same printable code point limits as the router.
function display(data, key) {
	let value = exists(data, key) ? data[key] : '';
	need(type(value) == 'string' && length(value) <= 4 * 80 && clean(value, 80) === value);
	return value;
}

function pushUrl(data) {
	let value = data.push_url;
	let parsed;
	try { parsed = url(value, [ 'rtmp', 'rtmps' ]); }
	catch (_) { refuse(400); }
	need(length(trim(parsed.path, '/')) > 0);
	return value;
}

function finish(job, state, now) {
	job.state = state;
	delete job.result;
	job.expires = now + RETAIN;
}

export function Jobs(mobile) {
	mobile = mobile ?? true;
	let jobs = {};
	let lastDevice = null, lastLoginClient = null;

	function sweep() {
		let now = nowSec();
		for (let uid in keys(jobs)) {
			let job = jobs[uid];
			if (now < job.expires)
				continue;
			if (job.kind == 'douyin' && index([ 'claimed', 'ready', 'live' ], job.state) >= 0)
				finish(job, 'closing', now);
			else
				delete jobs[uid];
		}
	}

	function router(data) {
		sweep();
		need(type(data) == 'object');
		let op = data.op, uid = text(data, 'id');
		need(!!match(uid, ID_RE));
		let job = jobs[uid], now = nowSec();
		let response = { ok: true, id: uid };
		if (op == 'device') {
			need(mobile, 503);
			return {
				...response, state: 'available',
				seen: lastDevice == null ? null : int(now - lastDevice),
				supports_login: lastLoginClient != null && (now - lastLoginClient) < 30
			};
		}
		if (op == 'open') {
			let kind = data.kind;
			need(index([ ...WEB_GRANTS, 'douyin', 'device_login', 'grant' ], kind) >= 0 && !job, 409);
			need(length(keys(jobs)) < MAX_JOBS, 429);
			job = { kind, id: uid, expires: now + PENDING, state: 'waiting' };
			if (kind == 'grant') {
				job.open_id = text(data, 'open_id');
				job.biz_code = text(data, 'biz_code');
			}
			if (kind == 'douyin') {
				need(mobile, 503);
				job.details = {
					label: display(data, 'label'),
					title: display(data, 'title'),
					area: display(data, 'area')
				};
			}
			if (kind == 'device_login') {
				need(mobile, 503);
				for (let _, j in jobs)
					need(!(j.kind == kind && j.state == 'waiting'), 409);
				job.label = display(data, 'label');
			}
			jobs[uid] = job;
		}
		else if (!job)
			return { ...response, state: 'expired' };
		else if (op == 'discard') {
			need(index([ ...WEB_GRANTS, 'grant', 'device_login' ], job.kind) >= 0);
			delete jobs[uid];
			return { ...response, state: 'ended' };
		}
		else if (op == 'poll') {
			if (job.state == 'ready')
				response.result = job.result;
		}
		else if (op == 'keep' || op == 'close') {
			need(job.kind == 'douyin');
			let roomId = text(data, 'room_id', 256, true);
			if (roomId)
				need(job.room_id == roomId, 409);
			if (op == 'keep') {
				need(length(roomId) > 0);
				if (job.state == 'ready' || job.state == 'live') {
					job.state = 'live';
					job.expires = now + LEASE;
					delete job.result;
					let age = now - job.device_at;
					response.device_age = age > 0 ? int(age) : 0;
				}
			}
			else if (job.state == 'waiting')
				finish(job, 'ended', now);
			else if (index([ 'claimed', 'ready', 'live' ], job.state) >= 0)
				finish(job, 'closing', now);
		}
		else
			refuse(400);
		return { ...response, state: job.state };
	}

	function oauth(query, kind) {
		kind ||= 'oauth';
		sweep();
		need(index(WEB_GRANTS, kind) >= 0 && type(query) == 'string');
		let data;
		try { data = parameters(query); }
		catch (_) { refuse(400); }
		let uid = text(data, 'state');
		let job = jobs[uid];
		need(job && job.kind == kind && job.state == 'waiting', 409);
		if (exists(data, 'error')) {
			finish(job, 'denied', nowSec());
			return;
		}
		let code = text(data, 'code', 1024);
		job.result = { state: uid, code };
		job.state = 'ready';
	}

	function grant(data) {
		sweep();
		need(type(data) == 'object');
		let uid = text(data, 'third_live_uuid');
		let job = jobs[uid];
		need(job && job.kind == 'grant', 409);
		need(equal(text(data, 'open_id'), job.open_id), 403);
		let biz = exists(data, 'biz_code') ? data.biz_code : job.biz_code;
		need(equal(biz, job.biz_code), 403);
		let token = text(data, 'live_token', 2048);
		if (job.state == 'ready')
			need(equal(token, job.result.live_token), 409);
		else {
			job.state = 'ready';
			job.result = { third_live_uuid: uid, live_token: token, open_id: job.open_id, biz_code: job.biz_code };
		}
		return { ok: true, code: 0 };
	}

	function app(data) {
		sweep();
		need(mobile, 403);
		need(type(data) == 'object');
		let op = data.op, now = nowSec();
		if (op == 'list') {
			lastDevice = now;
			let items = [];
			for (let _, j in jobs)
				if (j.kind == 'douyin' && j.state == 'waiting') {
					let rem = j.expires - now;
					push(items, { id: j.id, ...j.details, seconds: rem > 0 ? int(rem) : 0 });
				}
			let result = { ok: true, jobs: items };
			if (data.can_login === true) {
				lastLoginClient = now;
				let logins = [];
				for (let _, j in jobs)
					if (j.kind == 'device_login' && j.state == 'waiting')
						push(logins, { id: j.id, label: j.label });
				result.logins = logins;
			}
			return result;
		}
		let uid = text(data, 'id');
		need(!!match(uid, ID_RE));
		let job = jobs[uid];
		let response = { ok: true, id: uid };
		if (!job)
			return { ...response, state: 'expired' };
		if (op == 'login_result') {
			need(job.kind == 'device_login', 403);
			need(type(data.authorized) == 'bool' && job.state == 'waiting', 409);
			lastDevice = now;
			if (data.authorized) {
				job.state = 'ready';
				job.result = { authorized: true };
			}
			else
				finish(job, 'denied', now);
			return { ...response, state: job.state };
		}
		need(job.kind == 'douyin', 403);
		let claim = text(data, 'claim');
		need(isSecret(claim));
		if (op == 'claim' && job.state == 'waiting') {
			for (let _, other in jobs)
				need(!(other.kind == 'douyin' &&
					index([ 'claimed', 'ready', 'live', 'closing' ], other.state) >= 0), 409);
			job.state = 'claimed';
			job.claim = claim;
			job.device_at = now;
		}
		else if (op == 'reject' && job.state == 'waiting') {
			job.claim = claim;
			finish(job, 'denied', now);
		}
		else {
			need(equal(claim, job.claim), 403);
			if (op == 'started') {
				let roomId = text(data, 'room_id');
				let destination = pushUrl(data);
				if (job.state == 'claimed') {
					job.room_id = roomId;
					job.state = 'ready';
					job.expires = now + LEASE;
					job.result = { room_id: roomId, push_url: destination };
				}
				else if (job.state == 'ready' || job.state == 'live')
					need(roomId == job.room_id, 409);
			}
			else if (op == 'ended') {
				if (job.room_id)
					need(text(data, 'room_id') == job.room_id, 409);
				finish(job, 'ended', now);
			}
			else if (op == 'uncertain') {
				need(!job.room_id && index([ 'claimed', 'closing', 'uncertain' ], job.state) >= 0, 409);
				finish(job, 'uncertain', now);
			}
			else if (op == 'reject' && job.state == 'claimed')
				finish(job, 'denied', now);
			else
				need(index([ 'status', 'claim', 'reject' ], op) >= 0);
			job.device_at = now;
		}
		lastDevice = now;
		return { ...response, state: job.state };
	}

	return { jobs, sweep, router, oauth, grant, app };
};

export function callbackPage(languages) {
	let chosen = 'en', best = 0.0;
	for (let item in split(lc(languages || ''), ',')) {
		let m = match(item, /^[[:space:]]*(en|zh)(-[a-z0-9]+)*([[:space:]]*;[[:space:]]*q=(0(\.[0-9]{0,3})?|1(\.0{0,3})?))?[[:space:]]*$/);
		if (m) {
			let weight = m[4] ? (1.0 * m[4]) : 1.0;
			if (weight > best) {
				chosen = m[1];
				best = weight;
			}
		}
	}
	let lang = chosen == 'zh' ? 'zh-Hans' : 'en';
	let message = chosen == 'zh'
		? '已收到授权回调，可关闭此页。请回到路由器确认授权状态。'
		: 'Authorization response received. You can close this page. Return to the router to check authorization status.';
	return sprintf('<!doctype html><html lang="%s"><meta charset="utf-8">' +
		'<meta name="viewport" content="width=device-width, initial-scale=1">' +
		'<title>ConsoleLive</title><p>%s</p></html>', lang, message);
};

function makeResponse(status, body, opts) {
	opts ||= {};
	let hdrs = {
		'Cache-Control': opts.cache || 'no-store, private',
		'Referrer-Policy': 'no-referrer',
		'Content-Length': '' + length(body)
	};
	if (opts.location)
		hdrs.Location = opts.location;
	else {
		hdrs['Content-Type'] = (opts.html ? 'text/html' : 'application/json') + '; charset=utf-8';
		hdrs['Content-Security-Policy'] = "default-src 'none'; frame-ancestors 'none'";
		hdrs['X-Content-Type-Options'] = 'nosniff';
	}
	return { status, headers: hdrs, body };
}

export function handlePost(jobs, auth, path, headers, raw) {
	need(index([ '/v1/router', '/v1/app', '/v1/grant', '/bili/live' ], path) >= 0, 404);
	if (path != '/bili/live') {
		let token = auth[path];
		need(token && equal(headers.authorization, 'Bearer ' + token), 403);
	}
	let ct = trim(split(headers['content-type'] || '', ';')[0]);
	need(lc(ct) == 'application/json', 415);
	need(!headers['transfer-encoding'], 413);
	let size = int(headers['content-length'] || '0', 10);
	need(size > 0 && size <= 16384 && length(raw) == size, size > 16384 || size <= 0 ? 413 : 400);
	if (path == '/bili/live') {
		let secret = auth[path];
		need(secret && equal(headers['x-bilibili-signature'], digest.sha1(secret + raw)), 403);
	}
	let body;
	try { body = json(raw); }
	catch (_) { refuse(400); }
	need(type(body) == 'object');
	if (path == '/v1/router')
		return jobs.router(body);
	if (path == '/v1/app')
		return jobs.app(body);
	if (path == '/v1/grant')
		return jobs.grant(body);
	let data = exists(body, 'content') ? body.content : body;
	if (body.event == 'verify_webhooks') {
		need(type(data) == 'object' && type(data.data) == 'int');
		return { data: data.data };
	}
	return jobs.grant(data);
};

export function handleRequest(jobs, auth, method, target, headers, body) {
	if (method == 'GET') {
		if (target == '/bili/done' || target == '/douyin/done')
			return makeResponse(200, callbackPage(headers['accept-language'] || ''), { html: true });
		try {
			need(index(target, '#') < 0 && substr(target, 0, 1) == '/' && substr(target, 0, 2) != '//', 404);
			let q = index(target, '?');
			let path = q < 0 ? target : substr(target, 0, q);
			let query = q < 0 ? '' : substr(target, q + 1);
			let paths = { '/bili/oauth': 'oauth', '/douyin/oauth': 'douyin_web' };
			need(exists(paths, path), 404);
			jobs.oauth(query, paths[path]);
			return makeResponse(303, '', {
				location: replace(path, '/oauth', '/done'),
				cache: 'no-store'
			});
		}
		catch (_) {
			return makeResponse(400, compact({ ok: false }));
		}
	}
	if (method == 'POST') {
		try {
			let result = handlePost(jobs, auth, target, headers, body || '');
			return makeResponse(200, compact(result));
		}
		catch (e) {
			let st = refusedStatus(e);
			return makeResponse(st || 400, compact({ ok: false }));
		}
	}
	return makeResponse(405, compact({ ok: false }));
};

function formatHttp(resp) {
	let reasons = { '200': 'OK', '303': 'See Other', '400': 'Bad Request', '403': 'Forbidden',
		'404': 'Not Found', '405': 'Method Not Allowed', '409': 'Conflict', '413': 'Payload Too Large',
		'415': 'Unsupported Media Type', '429': 'Too Many Requests', '503': 'Service Unavailable' };
	let out = sprintf('HTTP/1.1 %d %s\r\nServer: ConsoleLive\r\nConnection: close\r\n',
		resp.status, reasons['' + resp.status] || 'Error');
	for (let k, v in resp.headers)
		out += k + ': ' + v + '\r\n';
	return out + '\r\n' + resp.body;
}

export function startServer(host, port, jobs, auth) {
	let listener = socket.create(socket.AF_INET, socket.SOCK_STREAM | socket.SOCK_NONBLOCK);
	assert(listener, 'socket failed');
	listener.setopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1);
	assert(listener.bind({ address: host, port }), 'bind failed');
	assert(listener.listen(32), 'listen failed');
	let boundPort = listener.sockname().port;

	let conns = [];
	function dropConn(c) {
		c.timer?.cancel();
		c.handle?.delete();
		try { c.sock.close(); } catch (_) {}
		let idx = index(conns, c);
		if (idx >= 0)
			splice(conns, idx, 1);
	}

	function onClient(sock) {
		let c = { sock, buf: '', head: null, method: null, target: null, headers: null, needLen: 0 };
		push(conns, c);
		c.timer = loop.timer(4000, () => dropConn(c));
		c.handle = loop.handle(sock.fileno(), () => {
			let chunk = sock.recv(4096);
			if (!chunk || !length(chunk))
				return dropConn(c);
			c.buf += chunk;
			if (!c.head) {
				if (length(c.buf) > 16384) {
					sock.send(formatHttp(makeResponse(413, compact({ ok: false }))));
					return dropConn(c);
				}
				let sep = index(c.buf, '\r\n\r\n');
				if (sep < 0)
					return;
				let lines = split(substr(c.buf, 0, sep), '\r\n');
				c.buf = substr(c.buf, sep + 4);
				let parts = split(lines[0], ' ');
				if (length(parts) < 2) {
					sock.send(formatHttp(makeResponse(400, compact({ ok: false }))));
					return dropConn(c);
				}
				c.method = parts[0];
				c.target = parts[1];
				c.headers = {};
				for (let i = 1; i < length(lines); i++) {
					let col = index(lines[i], ':');
					if (col > 0)
						c.headers[lc(substr(lines[i], 0, col))] = trim(substr(lines[i], col + 1));
				}
				c.head = true;
				c.needLen = c.method == 'POST' ? int(c.headers['content-length'] || '0', 10) : 0;
				if (c.needLen > 16384) {
					sock.send(formatHttp(makeResponse(413, compact({ ok: false }))));
					return dropConn(c);
				}
			}
			if (c.head && length(c.buf) >= c.needLen) {
				let resp = handleRequest(jobs, auth, c.method, c.target, c.headers, substr(c.buf, 0, c.needLen));
				try { sock.send(formatHttp(resp)); } catch (_) {}
				dropConn(c);
			}
		}, loop.ULOOP_READ);
	}

	let acceptHandle = loop.handle(listener.fileno(), () => {
		while (true) {
			let client = listener.accept();
			if (!client)
				break;
			onClient(client);
		}
	}, loop.ULOOP_READ);

	let sweepTimer;
	function scheduleSweep() {
		sweepTimer = loop.timer(5000, () => {
			jobs.sweep();
			scheduleSweep();
		});
	}
	scheduleSweep();

	return {
		port: boundPort,
		close: () => {
			sweepTimer?.cancel();
			acceptHandle?.delete();
			for (let c in [ ...conns ])
				dropConn(c);
			listener.close();
		}
	};
};
