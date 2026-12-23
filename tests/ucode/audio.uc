// Drive the actual asynchronous encoder using complete synthetic FLV tags.
import * as fs from 'fs';
import * as loop from 'uloop';
import { millis } from 'consolelive.core';
import { gain } from 'consolelive.audio';
import { parse } from 'consolelive.flv';

loop.init();
let levels = json(ARGV[0]), step = 0, tags = [], finished;
let audio = gain(tag => fs.stdout.write(tag), () => levels[min(int(step / 10), length(levels)-1)]);
assert(audio.status(millis()) == 0);
let feed = parse(header => fs.stdout.write(header), tag => push(tags, tag));
let raw = fs.stdin.read('all');
for (let n = 0; n < length(raw); n += 197)
	feed(substr(raw, n, 197));

function next() {
	while (length(tags)) {
		let tag = tags[0];
		let time = (ord(tag, 4) << 16) | (ord(tag, 5) << 8) | ord(tag, 6);
		if (time >= (step + 1) * 100) {
			step++;
			// Keep feeding at regular intervals so a two-second input does
			// not simulate a half-second audio dropout between batches.
			loop.timer(105, next);
			return;
		}
		audio.feed(shift(tags));
	}
	audio.finish(() => {
		finished = true;
		fs.stderr.write('level=' + audio.status(millis()) + '\n');
		assert(audio.status(millis() + 4000) == 0);
		loop.end();
	});
}
next();
if (!finished)
	loop.run();
assert(finished);
audio.close();
