// Shared ucode test harness for running packaged modules with private paths and synthetic UCI data.
import * as fs from 'fs';
import * as io from 'io';
import * as socket from 'socket';
import * as loop from 'uloop';
import { withStreams } from '../../root/usr/share/ucode/consolelive/descriptors.uc';

export const ROOT = fs.realpath(sourcepath(0, true) + '/../..');
export const LIB = ROOT + '/root/usr/share/ucode';

export function rmtree(path) {
	let st = fs.lstat(path);
	if (!st)
		return;
	if (st.type == 'directory') {
		for (let name in fs.lsdir(path) || [])
			if (name != '.' && name != '..')
				rmtree(path + '/' + name);
		fs.rmdir(path);
	}
	else
		fs.unlink(path);
};

export function mkdirs(path, mode) {
	if (fs.stat(path)?.type == 'directory')
		return;
	let parent = fs.dirname(path);
	if (parent && parent != path)
		mkdirs(parent, mode);
	fs.mkdir(path, mode ?? 0755);
};

export function withTemp(fn) {
	let dir = fs.mkdtemp('/tmp/cl-test.XXXXXX');
	assert(dir, 'mkdtemp failed');
	let res, err;
	try { res = fn(dir); }
	catch (e) { err = e; }
	rmtree(dir);
	if (err)
		die(err);
	return res;
};

export function deepEqual(a, b) {
	if ((type(a) == 'int' || type(a) == 'double') && (type(b) == 'int' || type(b) == 'double'))
		return a == b;
	if (type(a) != type(b))
		return false;
	if (type(a) == 'array') {
		if (length(a) != length(b))
			return false;
		for (let i = 0; i < length(a); i++)
			if (!deepEqual(a[i], b[i]))
				return false;
		return true;
	}
	if (type(a) == 'object') {
		let ka = sort(keys(a)), kb = sort(keys(b));
		if (join('\0', ka) != join('\0', kb))
			return false;
		for (let k in ka)
			if (!deepEqual(a[k], b[k]))
				return false;
		return true;
	}
	return a === b;
};

export function assertEq(actual, expected, msg) {
	assert(deepEqual(actual, expected),
		(msg ? msg + ': ' : '') + sprintf('expected %J, got %J', expected, actual));
};

export function assertRaises(fn, pattern, msg) {
	let caught = null;
	try { fn(); }
	catch (e) { caught = type(e) == 'object' ? e.message : '' + e; }
	assert(caught != null, (msg || 'expected error') + ' (no error thrown)');
	if (pattern) {
		let ok = type(pattern) == 'regexp' ? !!match(caught, pattern) : index(caught, pattern) >= 0;
		assert(ok, (msg || 'unexpected error') + ': ' + caught);
	}
	return caught;
};

// Temp-file backed subprocess runner: never deadlocks on >64KB I/O and never masks SIGCHLD.
export function runCmd(cmd, opts) {
	opts ||= {};
	let tmp = fs.mkdtemp('/tmp/cl-run.XXXXXX');
	assert(tmp, 'mkdtemp failed');
	let inPath = tmp + '/in', outPath = tmp + '/out', errPath = tmp + '/err';
	let inFd, outFd, errFd, oldCwd, rc, stdout = '', stderr = '', err;
	try {
		if (opts.input != null) {
			fs.writefile(inPath, opts.input);
			inFd = io.open(inPath, io.O_RDONLY | io.O_CLOEXEC);
		}
		else
			inFd = io.open('/dev/null', io.O_RDONLY | io.O_CLOEXEC);
		outFd = io.open(outPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
		errFd = io.open(errPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
		let full = cmd;
		if (opts.env) {
			let envArgs = [ 'env' ];
			if (opts.clearEnv)
				push(envArgs, '-i');
			for (let k, v in opts.env)
				push(envArgs, k + '=' + v);
			full = [ ...envArgs, ...cmd ];
		}
		if (opts.cwd) {
			oldCwd = fs.getcwd();
			assert(fs.chdir(opts.cwd), 'chdir failed: ' + opts.cwd);
		}
		rc = withStreams([ inFd, outFd, errFd ], () => system(full));
		outFd.close(); outFd = null;
		errFd.close(); errFd = null;
		stdout = fs.readfile(outPath) || '';
		stderr = fs.readfile(errPath) || '';
	}
	catch (e) { err = e; }
	if (oldCwd)
		fs.chdir(oldCwd);
	inFd?.close();
	outFd?.close();
	errFd?.close();
	rmtree(tmp);
	if (err)
		die(err);
	if (opts.check)
		assert(rc === 0, sprintf('command failed (%d): %s\n%s', rc, join(' ', cmd), stderr));
	return { rc, stdout, stderr };
};

export function evaluate(modules, expression, data, opts) {
	opts ||= {};
	let library = opts.library || LIB;
	let source = 'import * as fs from "fs";\nimport * as socket from "socket";\n';
	for (let name in filter(split(modules, /[[:space:]]+/), s => length(s) > 0))
		source += sprintf('import * as %s from "consolelive.%s";\n', name, name);
	source += 'let input = json(fs.stdin.read("all"));\n';
	source += 'try { let value = (' + expression + '); print(sprintf("%J", [true, value])); }\n';
	source += 'catch (e) { print(sprintf("%J", [false, e.message])); }';
	let res = runCmd([ 'ucode', '-S', '-L', library, '-e', source ], {
		input: sprintf('%J', data),
		check: true
	});
	let pair = json(res.stdout);
	if (!pair[0])
		die(pair[1]);
	return pair[1];
};

export function exercise(name, opts) {
	opts ||= {};
	let library = opts.library || LIB;
	return runCmd([ 'ucode', '-S', '-L', library, ROOT + '/tests/ucode/' + name, ...(opts.args || []) ], {
		env: opts.env,
		input: opts.input,
		check: true
	}).stdout;
};

export function freePort() {
	let sock = socket.create(socket.AF_INET, socket.SOCK_STREAM);
	assert(sock && sock.bind({ address: '127.0.0.1', port: 0 }));
	let port = sock.sockname().port;
	sock.close();
	return port;
};

export function waitFor(cond, ms, label) {
	let t0 = clock(true);
	let start = t0[0] * 1000 + int(t0[1] / 1000000);
	while (true) {
		if (cond())
			return;
		let t = clock(true);
		if (t[0] * 1000 + int(t[1] / 1000000) - start >= (ms || 4000))
			die('timeout waiting for ' + (label || 'condition'));
		sleep(15);
	}
};

export function readLine(sock) {
	let out = '';
	while (true) {
		let ch = sock.recv(1);
		if (!ch || !length(ch))
			break;
		out += ch;
		if (ch == '\n')
			break;
	}
	return out;
};

export function Runtime(opts) {
	opts ||= {};
	let base = fs.mkdtemp('/tmp/cl-rt.XXXXXX');
	assert(base, 'mkdtemp failed');
	let media = opts.media || (base + '/work');
	let panel = opts.panel || (base + '/panel');
	let config = base + '/consolelive';
	let pending = base + '/rpcd/uci-test/consolelive';
	let delta = base + '/delta';
	fs.mkdir(delta);
	let modRoot = base + '/consolelive-modules';
	let modDir = modRoot + '/consolelive';
	mkdirs(modDir);

	let rt = { base, media, panel, config, pending, delta, modules: modRoot };

	rt.tool = function(name, body) {
		let p = base + '/' + name;
		fs.writefile(p, '#!/bin/sh\n' + body + '\n');
		fs.chmod(p, 0700);
		return p;
	};

	rt.settings = function(fields, targets) {
		let text = "config relay 'main'\n";
		for (let k, v in fields || {})
			text += sprintf(" option %s '%s'\n", k, '' + v);
		if (targets)
			text += targets;
		fs.writefile(config, text);
		fs.chmod(config, 0600);
	};

	rt.settings({});
	function isolated(src) {
		src = replace(src, '/var/run/consolelive', media);
		src = replace(src, '/var/run/livepanel', panel);
		src = replace(src, '/var/run/rpcd', base + '/rpcd');
		src = replace(src, '/tmp/.uci/', delta + '/');
		src = replace(src, 'cursor()', sprintf("cursor('%s', '%s')", base, delta));
		src = replace(src, "'/etc/config'", sprintf("'%s'", base));
		src = replace(src, '/etc/config/', base + '/');
		src = replace(src, '/etc/init.d/consolelive', base + '/init');
		src = replace(src, '/etc/init.d/livepanel', base + '/init-panel');
		src = replace(src, '/etc/init.d/rpcd', base + '/rpc');
		src = replace(src, '/etc/init.d/', base + '/init.d/');
		src = replace(src, '/etc/rc.d/', base + '/rc.d/');
		src = replace(src, '/tmp/luci-', base + '/luci-');
		src = replace(src, '/usr/libexec/', ROOT + '/root/usr/libexec/');
		return src;
	}
	for (let name in fs.lsdir(LIB + '/consolelive') || []) {
		if (name == '.' || name == '..')
			continue;
		fs.writefile(modDir + '/' + name, isolated(fs.readfile(LIB + '/consolelive/' + name)));
	}
	let hooks = [ 'scripts/post-install', 'scripts/pre-deinstall', 'postrm.uc' ];
	for (let hook in hooks)
		fs.writefile(base + '/' + fs.basename(hook), isolated(fs.readfile(ROOT + '/' + hook)));
	rt.tool('init', 'echo "$@" >> "$0.calls"');
	rt.tool('init-panel', 'echo "$@" >> "$0.calls"');
	rt.tool('rpc', 'echo "$@" >> "$0.calls"');
	rt.tool('nft', '[ "$RULE" = 1 ]');
	rt.tool('qrencode', 'cat > "$0.input"\nfor i in $(seq 1 29); do printf "%58s\\n" ""; done');

	rt.invoke = function(file, args, raw, env) {
		let fullEnv = { PATH: base + ':' + (getenv('PATH') || '') };
		for (let k, v in env || {})
			fullEnv[k] = v;
		let entry = index(hooks, file) >= 0
			? base + '/' + fs.basename(file) : ROOT + '/' + file;
		return runCmd([ 'ucode', '-L', modRoot, entry, ...(args || []) ], {
			input: raw == null ? '' : raw,
			env: fullEnv,
			check: true
		}).stdout;
	};

	rt.rpc = function(method, data, opts) {
		opts ||= {};
		let name = opts.name || 'consolelive';
		let args = method == null ? [ 'list' ] : [ 'call', method ];
		let raw = sprintf('%J\n', data || {});
		return json(rt.invoke('root/usr/libexec/rpcd/' + name, args, raw, opts.env));
	};

	rt.display = function(data, opts) {
		opts ||= {};
		let channel = opts.channel || 'display';
		let raw = type(data) == 'string' ? data : sprintf('%J', data);
		let env = {
			REQUEST_METHOD: 'POST', HTTPS: 'on', REMOTE_ADDR: '192.168.88.8',
			SERVER_ADDR: '192.168.88.1', CONTENT_LENGTH: '' + length(raw),
			HTTP_HOST: 'lan.invalid', HTTP_ORIGIN: 'https://lan.invalid',
			CONTENT_TYPE: 'application/json'
		};
		for (let k, v in opts.env || {})
			env[k] = v;
		let entry = channel == 'douyin' ? 'livepanel-feed' : 'livepanel';
		let out = rt.invoke('htdocs/cgi-bin/' + entry, [], raw, env);
		let sep = index(out, '\r\n\r\n');
		assert(sep > 0, 'missing CGI headers');
		let header = substr(out, 0, sep), body = substr(out, sep + 4);
		assert(index(header, 'no-store') >= 0 && index(header, 'nosniff') >= 0 &&
			index(header, "frame-ancestors 'none'") >= 0);
		let result = json(body);
		assert((index(header, '403 Forbidden') >= 0) == (!result.ok));
		return result;
	};

	rt.cleanup = function() {
		rmtree(base);
	};

	return rt;
};

export function Service(name, args, rt) {
	let owned = !rt;
	rt ||= Runtime();
	let path = rt.base + '/test.sock';
	let port = freePort();
	let errPath = rt.base + '/svc.err';
	let nullFd = io.open('/dev/null', io.O_RDWR | io.O_CLOEXEC);
	let errFd = io.open(errPath, io.O_WRONLY | io.O_CREAT | io.O_TRUNC | io.O_CLOEXEC, 0600);
	loop.init();
	let exited = false;
	let proc = withStreams([ nullFd, nullFd, errFd ], () =>
		loop.process('ucode', [ '-S', '-L', rt.modules, ROOT + '/tests/ucode/' + name,
			path, '' + port, ...(args || []) ], { PATH: getenv('PATH') }, () => { exited = true; loop.end(); }));
	nullFd?.close();
	errFd?.close();
	assert(proc, 'failed to spawn service ' + name);
	let dead = false;
	try {
		waitFor(() => !!fs.lstat(path), 4000, 'startup of ' + name);
	}
	catch (e) {
		dead = true;
		system([ '/bin/kill', '-TERM', '' + proc.pid() ]);
		let errText = fs.readfile(errPath) || '';
		if (owned)
			rt.cleanup();
		die(e.message + (errText ? '\n' + errText : ''));
	}

	function stop() {
		if (!dead) {
			dead = true;
			if (!exited) {
				system([ '/bin/kill', '-TERM', '' + proc.pid() ]);
				let t = loop.timer(4000, () => { system([ '/bin/kill', '-KILL', '' + proc.pid() ]); loop.end(); });
				loop.run();
				t.cancel();
			}
		}
		if (owned)
			rt.cleanup();
	}

	function command(fields) {
		let sock = socket.create(socket.AF_UNIX, socket.SOCK_STREAM);
		assert(sock && sock.connect(path), 'cannot connect to service socket');
		let res, err;
		try {
			sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 3, 0 ]);
			let req = sprintf('%J\n', fields || {});
			assert(sock.send(req) == length(req));
			res = json(readLine(sock));
		}
		catch (e) { err = e; }
		sock.close();
		if (err)
			die(err);
		return res;
	}

	return { rt, path, port, pid: proc.pid(), command, stop };
};

export function suite(title) {
	let count = 0;
	return {
		test: (name, fn) => {
			fn();
			print('ok ', ++count, ' ', name, '\n');
		},
		done: () => print('PASS ', title, ' (', count, ' tests)\n')
	};
};
