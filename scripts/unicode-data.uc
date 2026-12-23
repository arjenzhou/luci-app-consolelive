#!/usr/bin/ucode
// Regenerate the small, paged Unicode 15.1.0 tables used by the router's chat filters.
// Pass a directory containing Unicode 15.1.0 UCD files:
//   UnicodeData.txt, CaseFolding.txt, CompositionExclusions.txt
import * as fs from 'fs';
import { sha256 } from 'digest';
import { atomic, compact } from '../root/usr/share/ucode/consolelive/core.uc';
import { points } from '../root/usr/share/ucode/consolelive/text.uc';

const ROOT = fs.realpath(sourcepath(0, true) + '/..');
const DEST = ROOT + '/root/usr/share/ucode/consolelive/unicode.txt';

let ucdDir = ARGV[0];
if (length(ARGV) != 1) {
	warn('usage: ucode -S scripts/unicode-data.uc <ucd-15.1.0-dir>\n');
	exit(2);
}

// Verify the exact 15.1.0 inputs before changing the installed table.
function records(name, hash) {
	let raw = fs.readfile(ucdDir + '/' + name);
	assert(raw && sha256(raw) == hash, 'missing or incorrect Unicode 15.1.0 file: ' + name);
	return split(raw, '\n');
}

let data = records('UnicodeData.txt', '2fc713e6a31a87c4850a37fe2caffa4218180fadb5de86b43a143ddb4581fb86');
let cases = records('CaseFolding.txt', '4e55acfdc32825a22e87670e9056a3bf94ad7c5400065778e9e10f8314372bcf');
let excluded = records('CompositionExclusions.txt', '59d2d9e3dfdf0a999cf9dae11d594f053631222679a2f5710315ea07f7fe82af');

let cat = {}, ccc = {}, rawDecomp = {}, compatFlag = {};
let rangeStart = null;
for (let line in data) {
	if (!length(line)) continue;
	let f = split(line, ';');
	let cp = int(f[0], 16), name = f[1], gc = f[2], comb = int(f[3], 10), dec = f[5];
	if (substr(name, -8) == ', First>') {
		rangeStart = [ cp, gc, comb ];
		continue;
	}
	if (substr(name, -7) == ', Last>' && rangeStart) {
		for (let p = rangeStart[0]; p <= cp; p++) {
			cat[p] = rangeStart[1];
			if (rangeStart[2]) ccc[p] = rangeStart[2];
		}
		rangeStart = null;
		continue;
	}
	cat[cp] = gc;
	if (comb) ccc[cp] = comb;
	if (length(dec)) {
		let isCompat = substr(dec, 0, 1) == '<';
		let body = isCompat ? substr(dec, index(dec, '>') + 2) : dec;
		rawDecomp[cp] = map(filter(split(body, ' '), s => length(s) > 0), h => int(h, 16));
		if (isCompat) compatFlag[cp] = true;
	}
}

let fold = {};
for (let line in cases) {
	let c = index(line, '#');
	if (c >= 0) line = substr(line, 0, c);
	line = trim(line);
	if (!length(line)) continue;
	let f = map(split(line, ';'), s => trim(s));
	if (f[1] == 'C' || f[1] == 'F') {
		let cp = int(f[0], 16);
		let out = '';
		for (let h in filter(split(f[2], ' '), s => length(s) > 0))
			out += uchr(int(h, 16));
		fold[cp] = out;
	}
}

let exclusions = {};
for (let line in excluded) {
	let c = index(line, '#');
	if (c >= 0) line = substr(line, 0, c);
	line = trim(line);
	if (length(line))
		exclusions[int(line, 16)] = true;
}

function isPrintable(cp) {
	if (cp == 0x20) return true;
	let gc = cat[cp];
	if (!gc) return false;
	let major = substr(gc, 0, 1);
	return major != 'C' && major != 'Z';
}

function isAlnum(cp) {
	let gc = cat[cp];
	if (!gc) return false;
	let major = substr(gc, 0, 1);
	return major == 'L' || major == 'N';
}

function expand(cp, compat) {
	let dec = rawDecomp[cp];
	if (!dec || (!compat && compatFlag[cp]))
		return [ cp ];
	let out = [];
	for (let part in dec)
		for (let x in expand(part, compat))
			push(out, x);
	return out;
}

function reorder(seq) {
	let arr = [ ...seq ];
	let n = length(arr);
	for (let i = 1; i < n; i++) {
		let cur = ccc[arr[i]] || 0;
		if (!cur) continue;
		let j = i;
		while (j > 0 && (ccc[arr[j - 1]] || 0) > cur) {
			let tmp = arr[j - 1];
			arr[j - 1] = arr[j];
			arr[j] = tmp;
			j--;
		}
	}
	return arr;
}

function hexBits(bitArr) {
	let out = '';
	for (let b = 0; b < 32; b++)
		out += sprintf('%02x', bitArr[b] || 0);
	return out;
}

let pages = {};
function getPage(idx) {
	if (!pages[idx])
		pages[idx] = {};
	return pages[idx];
}

for (let cp = 0; cp < 0x110000; cp++) {
	let pr = isPrintable(cp), dec = rawDecomp[cp], comb = ccc[cp] || 0;
	if (!pr && !dec && !comb) continue;
	let page = getPage(cp >> 8);
	let bit = cp & 255;
	if (pr) {
		page.printable ||= [];
		page.printable[bit >> 3] = (page.printable[bit >> 3] || 0) | (1 << (bit & 7));
	}
	if (isAlnum(cp)) {
		page.letters ||= [];
		page.letters[bit >> 3] = (page.letters[bit >> 3] || 0) | (1 << (bit & 7));
	}
	if (fold[cp])
		(page.fold ||= {})[cp] = fold[cp];
	if (comb)
		(page.class ||= {})[cp] = comb;
	if (!dec) continue;
	let nfd = reorder(expand(cp, false));
	let nfkd = reorder(expand(cp, true));
	if (!(length(nfd) == 1 && nfd[0] == cp))
		(page.nfd ||= {})[cp] = nfd;
	if (join(',', nfkd) != join(',', nfd))
		(page.nfkd ||= {})[cp] = nfkd;
	if (!compatFlag[cp] && length(dec) == 2 && !exclusions[cp] && !(ccc[dec[0]] || 0))
		(getPage(dec[0] >> 8).pairs ||= {})[dec[0] + ',' + dec[1]] = cp;
}

function escapeUnicode(s) {
	return join('', map(points(s), cp => cp <= 0xffff ? sprintf('\\u%04x', cp) :
		sprintf('\\u%04x\\u%04x', 0xd800 + ((cp - 0x10000) >> 10), 0xdc00 + (cp & 1023))));
}

let lines = [];
let indices = sort(map(keys(pages), k => int(k, 10)), (a, b) => a - b);
for (let idx in indices) {
	let obj = pages[idx];
	obj.printable = hexBits(obj.printable || []);
	obj.letters = hexBits(obj.letters || []);
	if (obj.letters == obj.printable)
		delete obj.letters;
	push(lines, idx + ' ' + replace(compact(obj), /[\x80-\xff]+/g, escapeUnicode));
}

assert(length(lines) == 625 && length(keys(fold)) == 1530 && fold[65] == 'a' && fold[223] == 'ss',
	'incomplete Unicode tables');
let parts = split(fs.readfile(DEST) || '', '\n--\n');
assert(length(parts) == 2 && index(parts[0], 'Unicode 15.1.0.') == 0 &&
	index(parts[0], 'COPYRIGHT AND PERMISSION NOTICE') >= 0, 'missing Unicode notice');
assert(atomic(DEST, parts[0] + '\n--\n' + join('\n', lines) + '\n') && fs.chmod(DEST, 0644),
	'could not save Unicode tables');
print('Generated ', length(lines), ' Unicode pages\n');
