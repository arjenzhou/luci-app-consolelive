// For the approved host application only. Never put the per-session key on a command line.
import { compact, hmac } from '../root/usr/share/ucode/consolelive/core.uc';
import { cut } from '../root/usr/share/ucode/consolelive/text.uc';
import { command } from '../root/usr/share/ucode/consolelive/descriptors.uc';

const DIR = sourcepath(0, true);
const CA = '/etc/ssl/certs/ca-certificates.crt';

function isPrivateIpv4(host) {
	if (type(host) != 'string')
		return false;
	let octs = iptoarr(host);
	if (length(octs) != 4)
		return false;
	return octs[0] == 10 || (octs[0] == 172 && octs[1] >= 16 && octs[1] <= 31) ||
		(octs[0] == 192 && octs[1] == 168);
}

function nowSec() {
	let t = clock(true);
	return t[0] + t[1] / 1000000000.0;
}

// Keep the host's event loop separate from the TLS worker. Only the signed
// body travels over a bounded pipe. No temporary files or command-line keys.
function deliver(host, port, cafile, body) {
	let args = [ 'timeout', '10', 'ucode', '-S', '-L', DIR + '/../root/usr/share/ucode',
		DIR + '/feed.uc', host, '' + port, cafile || CA ];
	if (!command(args, body, null, 0))
		die('handoff rejected');
}

// Call heartbeat once on authorized start and every 10s while still authorized.
// Call end on live end or revocation. Use the IP and port displayed by LuCI.
export function LiveCompanion(host, port, room, secret, opts) {
	opts ||= {};
	if (!isPrivateIpv4(host) || join('.', iptoarr(host)) !== host)
		die('LAN IPv4 required');
	if (type(room) != 'string' || !match(room, /^[1-9][0-9]{0,19}$/) ||
		type(secret) != 'string' || length(secret) != 43 || match(secret, /[^A-Za-z0-9_-]/))
		die('check room and one-time secret');
	if (!match('' + port, /^[1-9][0-9]{0,4}$/) || int(port, 10) > 65535)
		die('invalid port');
	let self = { key: secret, room, seq: 0, last: 0 };

	function post(kind, values) {
		if (!self.key || (kind == 'live_comment' && (!self.last || nowSec() - self.last > 25)))
			die('no active grant heartbeat');
		self.seq++;
		let event = { ...(values || {}), room: self.room, kind, ts: time(), seq: self.seq };
		let body = compact(event);
		let mac = hmac(self.key, body);
		let request = compact({ body, mac });
		let failed = null;
		try {
			if (opts.transport) {
				let resp = opts.transport('/cgi-bin/livepanel-feed', request);
				if (resp.status !== 200 || json(resp.body)?.ok !== true)
					die('handoff rejected');
			}
			else
				deliver(host, port, opts.cafile, request);
			if (kind == 'heartbeat')
				self.last = nowSec();
		}
		catch (e) {
			self.last = 0;
			failed = e;
		}
		if (kind == 'end') {
			self.key = null;
			self.last = 0;
		}
		if (failed)
			die(failed);
	}

	self.heartbeat = () => post('heartbeat');
	self.onInteraction = payload => {
		if (type(payload) != 'object' || payload.msg_type_str != 'live_comment' || payload.msg_type !== 2)
			return false;
		let mid = '' + (payload.msg_id ?? ''), content = payload.content;
		if (!match(mid, /^[0-9]{1,40}$/) || type(content) != 'string' || !length(content))
			return false;
		post('live_comment', { id: mid, text: cut(content, 240) });
		return true;
	};
	self.end = () => post('end');
	return self;
};
