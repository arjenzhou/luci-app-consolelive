// Run the production confirmation state machine against the in-memory broker.
import * as loop from 'uloop';
import { challenge } from 'consolelive.challenge';
import { uuid } from 'consolelive.core';
import { Jobs } from '../../companion/server_lib.uc';
import { assertEq } from './harness.uc';

loop.init();
for (let phase in [ 'immediate', 'delayed', 'cancel', 'expiry' ]) {
	let jobs = Jobs(), id = uuid(), polls = 0, outcome = null;
	let claim = replace(sprintf('%48s', ''), / /g, 'c');
	let grant = { room_id: 'one', push_url: 'rtmps://example.invalid/live/key' };
	function accept() {
		jobs.app({ id, op: 'started', claim, ...grant });
	}
	let state = challenge({
		kind: 'douyin', id, broker: true, interval: 10,
		api: (op, req, reply) => {
			assertEq(op, 'broker');
			if (req.op == 'poll') {
				polls++;
				if (phase == 'delayed' && polls == 3)
					accept();
			}
			reply(null, jobs.router({ id, op: req.op, ...(req.fields || {}) }));
		},
		ready: () => {
			jobs.app({ op: 'claim', id, claim });
			if (phase == 'immediate')
				accept();
		},
		done: (error, result) => {
			outcome = error || result;
			loop.end();
		}
	});
	state.begin();
	if (phase != 'immediate')
		assertEq(outcome, null);
	if (phase == 'cancel')
		state.cancel();
	if (phase == 'expiry')
		state.until = 0;
	if (!outcome) {
		let timer = loop.timer(1000, () => loop.end());
		loop.run();
		timer.cancel();
	}
	if (phase == 'cancel' || phase == 'expiry') {
		assertEq(outcome, phase == 'cancel' ? 'cancelled' : 'expired');
		assertEq(jobs.router({ id, op: 'close' }).state, 'closing');
		accept();
		assertEq(jobs.router({ id, op: 'poll' }).state, 'closing');
	}
	else {
		assertEq(outcome, grant);
		assertEq(polls, phase == 'immediate' ? 1 : 3);
	}
}
print('OK\n');
