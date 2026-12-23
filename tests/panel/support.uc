// Shared fixtures for running the packaged ucode under synthetic settings.
import * as fs from 'fs';
import { compact, hmac } from '../../root/usr/share/ucode/consolelive/core.uc';
import { Runtime, Service } from '../ucode/harness.uc';

export const HOST = '192.168.88.1';
export const TV = '192.168.88.8';
export const PEER = '192.168.88.9';
export const SESSION = '12345678-1234-4567-8890-123456789123';

export function withPanel(fn) {
	let rt = Runtime();
	let svc, err;
	try {
		fs.mkdir(rt.panel, 0700);
		let corePath = rt.modules + '/consolelive/core.uc';
		let offsetPath = rt.base + '/offset';
		fs.writefile(offsetPath, '0');
		fs.writefile(corePath, replace(fs.readfile(corePath), 'return 1000 * t[0]',
			sprintf("return int(fs.readfile('%s')) + 1000 * t[0]", offsetPath)));
		svc = Service('panel.uc', [ rt.panel + '/control.sock', SESSION ], rt);

		function advance(seconds) {
			let cur = int(fs.readfile(offsetPath), 10);
			fs.writefile(offsetPath, '' + (cur + int(1000 * seconds)));
			svc.command();
		}

		function admin(action, fields) {
			return rt.rpc('control', { action, input: sprintf('%J', fields || {}) }, { name: 'livepanel' });
		}

		function call(action, fields) {
			let reply = admin(action, fields);
			assert(reply.ok, sprintf('action %s failed: %J', action, reply));
			return reply;
		}

		function preview() { return call('preview'); }
		function status() { return rt.rpc('status', {}, { name: 'livepanel' }); }

		function display(action, ip, fields) {
			return rt.display({ action, ...(fields || {}) }, { env: { REMOTE_ADDR: ip || TV } });
		}

		function bridge(op, fields) {
			return svc.command({ inject: { channel: 'bridge', input: { op: op || 'comment', ...(fields || {}) } } });
		}

		function pin() {
			return call('pair', { peer: TV, approved: true }).pin;
		}

		function pair() {
			return display('pair', TV, { code: pin() }).token;
		}

		function dy() {
			return call('dy_start', { room: '115', peer: PEER, approved: true }).secret;
		}

		function dyEvent(key, seq, kind, peer, fields) {
			let ev = { kind: kind || 'heartbeat', room: '115', seq: seq ?? 1, ts: time(), ...(fields || {}) };
			let body = compact(ev);
			let mac = hmac(key, body);
			return rt.display({ body, mac }, { channel: 'douyin', env: { REMOTE_ADDR: peer || PEER } });
		}

		function project() {
			return call('bili_project', { app_id: '123', access_key: 'sample', access_secret: 'secret',
				identity: 'test', room: '115', approved: true });
		}

		fn({ rt, service: svc, advance, admin, call, preview, status, display, bridge, pin, pair, dy, dyEvent, project });
	}
	catch (e) { err = e; }
	svc?.stop();
	rt.cleanup();
	if (err)
		die(err);
};
