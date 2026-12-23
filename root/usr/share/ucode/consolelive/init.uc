// Called by the two declarative /etc/init.d entry points. Image builders
// can read their boot order without executing a foreign-architecture binary.
import * as fs from 'fs';
import { connect, error } from 'ubus';
import { check, config, enabled } from 'consolelive.core';
import { WORK, plan, directory, clear, links, stopInstances, removeTable } from 'consolelive.service';
import { syncChat } from 'consolelive.ingest';
import { prune } from 'consolelive.accounts';

let name = fs.basename(fs.realpath(ARGV[0]) || '');
let action = ARGV[1], bus;
if (name != 'consolelive' && name != 'livepanel')
	exit(1);

function service(op, spec) {
	let reply = bus.call('service', op, spec || { name });
	check(!error() && (op != 'list' || type(reply) == 'object'), 'service');
	return reply;
}

function show() {
	return service('list')?.[name] || {};
}

function stop(keepRules) {
	stopInstances(name, service);
	clear(name, keepRules);
}

function start() {
	let data = config(name), main = data.main;
	let iface = main.interface || 'lan', net;
	if (name == 'consolelive' && match(iface, /^[a-zA-Z0-9_]{1,32}$/))
		net = bus.call('network.interface.' + iface, 'status');
	let spec = plan(name, data, net);
	if (name == 'consolelive') {
		// Keep the last guard during a transient network outage. On an
		// explicit disable, quiesce any old receiver before releasing it.
		if (!spec.instances.media && !(enabled(main.enabled) && enabled(main.approved) && enabled(main.ps5_redirect))) {
			if (show().instances?.media)
				stop();
			else
				removeTable(name);
		}
		if (length(keys(spec.instances)))
			directory(WORK);
		if (!spec.instances.accounts && fs.lstat(WORK)?.type == 'directory')
			prune(WORK, data);
		if (spec.instances.media && enabled(main.ps5_redirect) && show().instances?.media?.running)
			syncChat(enabled(main.ps5_chat));
	}
	service('set', spec);
}

try {
	if (index([ 'enable', 'disable', 'enabled' ], action) >= 0)
		exit(links(name, action) ? 0 : 1);
	if (action == 'depends')
		exit(0);
	// Some OpenWrt releases call start unconditionally after replacing a
	// package. Respect each service's boot setting on a reinstall as well.
	if (action == 'start' && getenv('PKG_UPGRADE') == '1')
		action = links(name, 'enabled') ? 'restart' : 'stop';
	let lock = fs.open('/var/lock/procd_' + name + '.lock', 'ae', 0600);
	check(lock?.lock('x'), 'busy');
	bus = connect();
	check(bus, 'ubus');
	switch (action) {
	case 'boot':
	case 'reload':
	case 'start':
		start();
		break;
	case 'stop':
	case 'shutdown':
		stop();
		break;
	case 'restart':
		stop(true);
		start();
		break;
	case 'info':
		print(sprintf('%J\n', show()));
		break;
	case 'status':
	case 'running':
		let active = filter(values(show().instances || {}), item => !!item.running);
		if (action == 'status')
			print(length(active) ? 'running\n' : 'not running\n');
		exit(length(active) ? 0 : 1);
	default:
		warn('Usage: ' + name + ' start|stop|restart|reload|enable|disable|enabled|status|running|info\n');
		exit(1);
	}
	bus.disconnect();
	lock.close();
}
catch (_) {
	warn('ConsoleLive: service operation failed\n');
	exit(1);
}
