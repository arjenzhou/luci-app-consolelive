#!/usr/bin/ucode
// Offline protocol checks for the local PS5 broadcast chat display endpoint.
import * as socket from 'socket';
import { evaluate, Service, readLine, assertEq, suite } from './ucode/harness.uc';

function parseLine(line) {
	let r = evaluate('irc', 'irc.parseLine(input)', line);
	return [ r.command, r.args, r.trailing ];
}

function cleanText(value) {
	return evaluate('text', "text.clean(input,300,'chat')", value);
}

function readUntil(sock, marker) {
	let lines = [];
	while (true) {
		let raw = readLine(sock);
		if (!length(raw))
			return lines;
		let line = rtrim(raw, '\r\n');
		push(lines, line);
		if (index(line, marker) >= 0)
			return lines;
	}
}

function connectFrom(port, localAddr) {
	let sock = socket.create(socket.AF_INET, socket.SOCK_STREAM);
	assert(sock, 'socket failed');
	sock.setopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, [ 2, 0 ]);
	if (localAddr)
		assert(sock.bind({ address: localAddr, port: 0 }), 'bind failed');
	assert(sock.connect({ address: '127.0.0.1', port }), 'connect failed');
	return sock;
}

let t = suite('irc');

t.test('test_parse_and_text_sanitizing', () => {
	assertEq(parseLine('CAP REQ :twitch.tv/tags twitch.tv/commands'),
		[ 'CAP', [ 'REQ' ], 'twitch.tv/tags twitch.tv/commands' ]);
	assertEq(parseLine('PING :tmi.twitch.tv'), [ 'PING', [], 'tmi.twitch.tv' ]);
	assertEq(parseLine('JOIN #room'), [ 'JOIN', [ '#room' ], null ]);
	assertEq(parseLine(''), [ '', [], null ]);
	assertEq(cleanText('a\r\nb' + chr(0) + 'c'), 'a b c');
	assertEq(length(cleanText(replace(sprintf('%500s', ''), / /g, 'x'))), 300);
	assertEq(cleanText(null), '');
	assertEq(cleanText(' \r\n '), '');
});

function withIrc(fn) {
	let srv = Service('irc.uc', [ '127.0.0.1' ]);
	let err;
	try {
		fn({
			port: srv.port,
			publish: (text, name) => srv.command({ text, name }).sent,
			count: () => srv.command().clients
		});
	}
	catch (e) { err = e; }
	srv.stop();
	if (err)
		die(err);
}

t.test('test_only_the_configured_console_can_join', () => {
	withIrc(irc => {
		let sock = connectFrom(irc.port, '127.0.0.2');
		let err;
		try {
			assertEq(sock.recv(16) || '', '');
			assertEq(irc.count(), 0);
			assertEq(irc.publish('not for this client'), 0);
		}
		catch (e) { err = e; }
		sock.close();
		if (err)
			die(err);
	});
});

t.test('test_ps5_handshake_and_message_push', () => {
	withIrc(irc => {
		let sock = connectFrom(irc.port);
		let err;
		try {
			sock.send('CAP REQ :twitch.tv/tags twitch.tv/commands\r\n' +
				'PASS oauth:local-secret-token\r\n' +
				'NICK ps5\r\n' +
				'JOIN #myroom\r\n');
			let lines = readUntil(sock, 'ROOMSTATE #myroom');
			let joined = readUntil(sock, 'USERSTATE #myroom');
			let output = join('\n', [ ...lines, ...joined ]);
			assert(index(output, 'CAP * ACK :twitch.tv/tags twitch.tv/commands') >= 0);
			assert(index(output, ' 001 ps5 :Welcome') >= 0);
			assert(index(output, 'JOIN #myroom') >= 0);
			assert(index(output, ' 353 ps5 = #myroom :ps5') >= 0);
			assert(index(output, ' 366 ps5 #myroom') >= 0);
			assert(index(output, 'local-secret-token') < 0);
			assertEq(irc.count(), 1);
			assertEq(irc.publish('你\n好'), 1);
			let line = readLine(sock);
			assert(index(line, 'PRIVMSG #myroom :你 好') >= 0);
			assert(index(line, 'display-name=') >= 0);
			assert(index(line, 'local-secret-token') < 0);
			assert(index(line, 'display-name=Viewer;') >= 0);
			assertEq(irc.publish('你好', '春 风;bad=1!@\\\r\n'), 1);
			let sample = readLine(sock);
			assert(index(sample, 'display-name=春\\s风\\:bad=1!@\\\\;') >= 0, sample);
			assert(index(sample, ' :春风bad1!viewer@') >= 0, sample);
			assert(substr(sample, -length('PRIVMSG #myroom :你好\r\n')) == 'PRIVMSG #myroom :你好\r\n');
			assertEq(length(split(sample, '\n')) - 1, 1);
			sock.send('PING :tmi.twitch.tv\r\n');
			let pong = readLine(sock);
			assert(index(pong, 'PONG') >= 0);
		}
		catch (e) { err = e; }
		sock.close();
		if (err)
			die(err);
		for (let i = 0; i < 20; i++) {
			if (irc.count() == 0)
				break;
			sleep(15);
		}
		assertEq(irc.count(), 0);
	});
});

t.test('test_only_joined_clients_receive_clean_messages', () => {
	withIrc(irc => {
		assertEq(irc.publish('ignored'), 0);
		let sock = connectFrom(irc.port);
		let err;
		try {
			sock.send('NICK early\r\n');
			readUntil(sock, 'GLOBALUSERSTATE');
			assertEq(irc.publish('before join'), 0);
			sock.send('JOIN #room\r\n');
			readUntil(sock, 'USERSTATE #room');
			assertEq(irc.publish(' \r\n '), 0);
			assertEq(irc.publish('a\r\nb'), 1);
			let line = readLine(sock);
			assert(index(line, 'PRIVMSG #room :a b') >= 0);
			sock.send('QUIT\r\n');
			assert(index(readLine(sock), 'Closing Link') >= 0);
		}
		catch (e) { err = e; }
		sock.close();
		if (err)
			die(err);
		assertEq(irc.count(), 0);
	});
});

t.done();
