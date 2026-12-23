// Build the procd service description with per-instance change detectors.
// A target or volume edit must leave the publisher and its input rules alone.
import { command } from 'consolelive.descriptors';
import * as fs from 'fs';
import { sha256 } from 'digest';
import { check, compact, enabled, millis, profile } from 'consolelive.core';
import { networkRange } from 'consolelive.ingest';

export const WORK = '/var/run/consolelive';
const LIB = '/usr/libexec/';
const COMMON = [ 'interface', 'publisher', 'approved', 'ps5_redirect', 'mode', 'pc' ];

export function directory(path) {
	fs.mkdir(path, 0700);
	let stat = fs.lstat(path);
	check(stat?.type == 'directory' && stat.uid == fs.stat('/proc/self').uid && fs.chmod(path, 0700), 'runtime');
};

function digest(section, fields) {
	return sha256(compact(map(fields, key => section?.[key] ?? '')));
}

function instance(command, timeout) {
	return { command: [ LIB + command ], respawn: [ '3600', '5', '3' ],
		term_timeout: timeout, stderr: true, limits: { core: '0 0' } };
}

function trigger(name, iface) {
	return [ iface ? 'interface.*' : 'config.change',
		[ 'if', [ 'eq', iface ? 'interface' : 'package', iface || name ],
			[ 'run_script', '/etc/init.d/' + name, 'reload' ] ], 1000 ];
}

export function plan(name, data, net) {
	let main = data.main || {}, instances = {};
	let plan = { name, script: '/etc/init.d/' + name, instances, triggers: [ trigger(name) ] };
	if (name == 'livepanel') {
		if (enabled(main.enabled))
			instances.panel = { ...instance('livepanel-service', 15), file: [ '/etc/config/livepanel' ] };
		return plan;
	}
	check(name == 'consolelive');
	let iface = main.interface || 'lan';
	if (match(iface, /^[a-zA-Z0-9_]{1,32}$/))
		push(plan.triggers, trigger(name, iface));
	let accounts = !!main.dy_client;
	for (let section in values(data))
		if (section['.type'] == 'target' && (section.kind == 'bili' || section.kind == 'douyin'))
			accounts = true;
	if (accounts)
		instances.accounts = { ...instance('consolelive-accounts', 8), file: [ '/etc/config/consolelive' ] };
	let mode = main.mode, device = net?.l3_device, addr = net?.['ipv4-address']?.[0];
	if (!enabled(main.enabled) || !enabled(main.approved) || !main.publisher ||
	    index([ 'http', 'studio', 'lan', 'rtmp' ], mode) < 0 || !net?.up || !addr ||
	    type(device) != 'string' || !match(device, /^[a-zA-Z0-9_.-]{1,15}$/))
		return plan;
	let subnet;
	try { subnet = networkRange(addr.address, addr.address + '/' + addr.mask).subnet; }
	catch (_) { return plan; }

	let fields = [ ...COMMON ];
	if (mode == 'http' || mode == 'studio') {
		push(fields, 'reuse_link', 'http_scope', 'http_limit');
		if (mode == 'studio')
			push(fields, 'preview');
	}
	else if (mode == 'rtmp')
		push(fields, 'url', 'key');
	let env = { CONSOLELIVE_ADDRESS: addr.address, CONSOLELIVE_NETWORK: subnet };
	instances.media = { ...instance('consolelive', 35), netdev: [ device ],
		env: { ...env, CONSOLELIVE_CONFIG: digest(main, fields) } };
	if (enabled(main.bili_chat) || enabled(main.ext_chat) || (enabled(main.ps5_redirect) && enabled(main.ps5_chat))) {
		let hash = digest(main, [ 'interface', 'publisher', 'enabled', 'approved', 'ps5_redirect',
			'ps5_chat', 'ps5_names', 'bili_chat', 'ext_chat', 'ext_chat_key', 'ext_chat_ref', 'bili_profile', 'blocked' ]);
		if (profile(main.bili_profile))
			hash += ':' + digest(data[main.bili_profile], [ 'kind', 'bili_client', 'bili_secret', 'redirect', 'expected_room' ]);
		instances.comments = { ...instance('consolelive-chat', 6), netdev: [ device ],
			env: { ...env, CONSOLELIVE_CONFIG: hash } };
	}
	return plan;
};

export function removeTable(name) {
	check(name === 'consolelive' || name === 'consolelive_panel', 'table');
	command([ 'nft', 'delete', 'table', 'ip', name ]);
};

// A rejected delete or a timed-out worker must keep its sockets and firewall.
// The caller checks each ubus result, including calls without a response body.
export function stopInstances(name, call, timeout) {
	function list() {
		let result = call('list');
		check(type(result) == 'object', 'service');
		if (!exists(result, name))
			return null;
		let entry = result[name];
		check(type(entry) == 'object' && (!exists(entry, 'instances') || type(entry.instances) == 'object'), 'service');
		return entry.instances || {};
	}
	let instances = list();
	if (instances == null)
		return;
	call('delete');
	let deadline = millis() + (timeout ?? 36000);
	for (let instance in values(instances)) {
		let pid = instance.pid;
		if (type(pid) == 'int' && pid > 1)
			while (fs.access('/proc/' + pid)) {
				check(millis() < deadline, 'stop');
				sleep(50);
			}
	}
	check(!length(keys(list() || {})), 'stop');
};

export function clear(name, keepRules) {
	if (name == 'livepanel') {
		fs.unlink('/var/run/livepanel/control.sock');
		removeTable('consolelive_panel');
		return;
	}
	for (let file in [ 'worker', 'session', 'chat', 'comments', 'chat_pid', 'studio', 'control.sock',
		'ingest', 'http', 'progress', 'accounts.sock', 'preview-id', 'irc', 'ps5.sock' ])
		fs.unlink(WORK + '/' + file);
	if (!keepRules)
		removeTable('consolelive');
};

export function links(name, action) {
	check(name == 'consolelive' || name == 'livepanel');
	let src = '/etc/init.d/' + name;
	if (action == 'enabled') {
		for (let path in fs.glob('/etc/rc.d/S[0-9][0-9]' + name) || [])
			if (fs.realpath(path) === src)
				return true;
		return false;
	}
	let order = {};
	if (action == 'enable') {
		for (let line in split(fs.readfile(src, 1024) || '', '\n')) {
			let entry = match(line, /^(START|STOP)=([0-9]{2})$/);
			if (entry) {
				check(!exists(order, entry[1]), 'startup');
				order[entry[1]] = entry[2];
			}
		}
		check(order.START && order.STOP, 'startup');
	}
	for (let path in fs.glob('/etc/rc.d/[SK][0-9][0-9]' + name) || [])
		if (fs.lstat(path)?.type == 'link')
			fs.unlink(path);
	if (action == 'enable')
		for (let prefix in [ 'S' + order.START, 'K' + order.STOP ])
			check(fs.symlink('../init.d/' + name, '/etc/rc.d/' + prefix + name), 'startup');
	return true;
};
