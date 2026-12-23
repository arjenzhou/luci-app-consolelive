#!/usr/bin/ucode
// Offline volume changes using real AAC, synthetic pictures and mock UCI.
import * as fs from 'fs';
import * as math from 'math';
import * as struct from 'struct';
import { ROOT, LIB, mkdirs, runCmd, Runtime, evaluate, assertEq, suite } from './ucode/harness.uc';

function ffmpeg(args, data) {
	return runCmd([ 'ffmpeg', '-nostdin', '-loglevel', 'error', '-xerror', ...args, 'pipe:1' ],
		{ input: data, check: true }).stdout;
}

function sample(rate, channels, strength) {
	return ffmpeg([
		'-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=25',
		'-f', 'lavfi', '-i', sprintf('sine=frequency=400:sample_rate=%d', rate),
		'-t', '5', '-ac', '' + channels, '-af', 'volume=' + strength,
		'-c:a', 'aac', '-c:v', 'libx264', '-f', 'flv'
	]);
}

function pcmRaw(data) {
	return ffmpeg([ '-f', 'flv', '-i', 'pipe:0', '-ac', '1', '-f', 'f32le' ], data);
}

function tags(data) {
	let pos = 13, out = [], n = length(data);
	while (pos < n) {
		let size = (ord(data, pos + 1) << 16) | (ord(data, pos + 2) << 8) | ord(data, pos + 3);
		let end = pos + 15 + size;
		push(out, substr(data, pos, end - pos));
		pos = end;
	}
	return out;
}

function convert(data, levels, mock) {
	let rt, env;
	if (mock) {
		rt = Runtime();
		rt.tool('ffmpeg', mock);
		env = { PATH: rt.base + ':' + (getenv('PATH') || '') };
	}
	let res, err;
	try {
		res = runCmd([ 'ucode', '-S', '-L', LIB, ROOT + '/tests/ucode/audio.uc', sprintf('%J', levels) ],
			{ env, input: data });
	}
	catch (e) { err = e; }
	if (rt)
		rt.cleanup();
	if (err)
		die(err);
	assert(res.rc === 0, res.stderr);
	assert(!!match(res.stderr, /^level=-?[0-9]+\n$/), 'unexpected stderr: ' + res.stderr);
	return [ res.stdout, int(split(res.stderr, '=')[1], 10) ];
}

let t = suite('audio');

t.test('test_live_changes_copy_pictures_and_timestamps', () => {
	let data = sample(48000, 2, 1);
	let pair = convert(data, [ 100, 200, 100, 50, 150 ]);
	let changed = pair[0], level = pair[1];
	assertEq(level, 150);
	let beforeTags = tags(data), afterTags = tags(changed);
	assertEq(length(beforeTags), length(afterTags));
	for (let i = 0; i < length(beforeTags); i++) {
		let b = beforeTags[i], a = afterTags[i];
		assertEq(substr(b, 0, 1) + substr(b, 4, 7), substr(a, 0, 1) + substr(a, 4, 7));
		if (ord(b, 0) != 8 || ord(b, 12) == 0)
			assertEq(b, a);
	}
	let orig = pcmRaw(data), adj = pcmRaw(changed);
	assertEq(length(orig), length(adj));
	let factors = [ 1.0, 2.0, 1.0, 0.5, 1.5 ];
	for (let sec = 0; sec < length(factors); sec++) {
		let start = (48000 * sec + 18000) * 4;
		let count = 18000;
		let sumA = 0.0, sumO = 0.0;
		for (let off = 0; off < count * 4; off += 4) {
			let va = struct.unpack('<f', substr(adj, start + off, 4))[0];
			let vo = struct.unpack('<f', substr(orig, start + off, 4))[0];
			sumA += va * va;
			sumO += vo * vo;
		}
		let ratio = math.sqrt(sumA / sumO);
		assert(math.abs(ratio - factors[sec]) <= 0.04,
			sprintf('sec %d ratio=%f expected=%f', sec, ratio, factors[sec]));
	}
});

t.test('test_loud_mono_peaks_are_limited', () => {
	let pair = convert(sample(44100, 1, 6), [ 300 ]);
	assertEq(pair[1], 300);
	let raw = pcmRaw(pair[0]);
	let peak = 0.0;
	for (let off = 44100 * 4; off < 88200 * 4; off += 4) {
		let v = math.abs(struct.unpack('<f', substr(raw, off, 4))[0]);
		if (v > peak)
			peak = v;
	}
	assert(peak > 0.80 && peak < 1.0, 'peak=' + peak);
});

t.test('test_bypass_at_original_level_and_on_failure', () => {
	let data = sample(48000, 2, 1);
	assertEq(convert(data, [ 100 ], 'exit 1'), [ data, 100 ]);
	assertEq(convert(data, [ 200 ], 'exit 1'), [ data, -1 ]);
	assertEq(convert(data, [ 150 ], 'exec sleep 5'), [ data, -1 ]);
});

t.test('test_unknown_audio_and_no_audio', () => {
	let header = 'FLV\x01\x05\x00\x00\x00\x09\x00\x00\x00\x00';
	let other = '\x08\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x2f\x01\x00\x00\x00\x0d';
	assertEq(convert(header, [ 200 ]), [ header, 0 ]);
	assertEq(convert(header + other, [ 200 ]), [ header + other, -1 ]);
});

t.test('test_reload_only_when_settings_change', () => {
	let rt = Runtime(), err;
	try {
		rt.settings({ volume: 150 });
		let newPath = rt.base + '/new';
		fs.writefile(newPath, replace(fs.readfile(rt.config), '150', '200'));
		assertEq(evaluate('audio', `(() => {
			let get = audio.volumeReader(), first = get(), second = get();
			fs.rename(input[0], input[1]);
			return [first,second,get()];
		})()`, [ newPath, rt.config ], { library: rt.modules }), [ 150, 150, 200 ]);
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
});

t.test('test_isolated_save_and_pending_changes', () => {
	let rt = Runtime(), err;
	try {
		rt.settings({ volume: 100, mode: 'studio' });
		function save(level) {
			return rt.rpc('volume', { level });
		}
		for (let level in [ null, true, -1, 0, 49, 101, 301, 100.0, '150', '100; other' ])
			assertEq(save(level).error, 'invalid', sprintf('%J', level));
		mkdirs(fs.dirname(rt.pending));
		for (let p in [ rt.pending, rt.delta + '/consolelive' ]) {
			fs.writefile(p, 'pending');
			assertEq(save(150).error, 'pending');
			fs.unlink(p);
		}
		assertEq(rt.rpc('status').volume, 100);
		assertEq(save(150), { ok: true, level: 150 });
		let inode = fs.stat(rt.config).inode;
		assert(save(150).ok);
		assertEq(fs.stat(rt.config).inode, inode);
		assertEq(rt.rpc('status').volume, 150);
		assert(index(fs.readfile(rt.config), 'studio') >= 0);
		assert(!fs.lstat(rt.base + '/init.calls'));
		assertEq(fs.stat(rt.config).mode & 0777, 0600);
		assertEq(fs.glob(rt.media + '/changes.*') || [], []);
	}
	catch (e) { err = e; }
	rt.cleanup();
	if (err)
		die(err);
});

t.done();
