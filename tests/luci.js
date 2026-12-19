'use strict';
// Offline LuCI contract test. Neither a live rpcd connection nor real credentials are needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.join(__dirname, '../htdocs/luci-static/resources');
const fields = new Map();
const values = {};
const calls = [];
let status = {state: 'stopped', enabled: false, chat: 'off'};
const diagnostic = {enabled: true, configured: true, neighbor: true, ffmpeg: true, python3: true,
	mode: 'http', port: 'listening', matched: 0, memory: 128};
let poller;

String.prototype.format = function(...args) {
	return this.replace(/%[ds]/g, () => String(args.shift()));
};
function element(name, attrs = {}, content = []) {
	const children = Array.isArray(content) ? content : [content];
	assert(!children.includes(undefined), 'unknown layout field in ' + name);
	return {
		name, attrs, children, hidden: 'hidden' in attrs, dataset: {}, style: {}, classList: {add() {}, contains() { return false; }},
		get lastElementChild() { return this.children.at(-1); },
		setAttribute(key, value) { this.attrs[key] = value; },
		append(...nodes) { assert(!nodes.includes(undefined)); this.children.push(...nodes); },
		appendChild(node) { this.children.push(node); },
		replaceChildren(...nodes) { this.children = nodes; },
		querySelector() { return null; }, querySelectorAll() { return []; }, closest() { return null; },
		addEventListener(event, handler) { if (event === 'click') this.click = handler; },
		getContext() { return null; }
	};
}
const uci = {
	load: async () => {}, get: (_, id, key) => key === 'kind' && id === 'mine' ? 'bili' : values[key],
	sections: () => [{'.name': 'mine', kind: 'bili'}, {'.name': 'other', kind: 'douyin'}]
};

function field(type, name, title, description) {
	const choices = [];
	const entry = { option: name, title, description, choices, deps: [],
		value(key) { choices.push(key); }, depends(...args) { this.deps.push(args); },
		renderWidget() {}, isActive() { return true; }, parse() {}, write() {},
		formvalue() { return values[name]; }, cfgvalue() { return values[name]; }
	};
	if (name === '_targets') {
		entry.subsection = { option: field, render() {}, renderMoreOptionsModal() {},
			renderSectionAdd() {}, handleAdd() {}, handleModalCancel() {} };
	}
	return entry;
}

class Form {
	section() {
		const main = { map: this, checkDepends() {}, tab() {},
			taboption(tab, ...args) {
				const item = Object.assign(field(...args), {tab});
				fields.set(item.option, item);
				return item;
			},
			async renderOptions(tab) {
				return element('fieldset', {}, Array.from(fields.values()).filter(f => f.tab === tab)
					.map(f => Object.assign(element('div'), {dataset: {name: f.option}})));
			}
		};
		this.main = main;
		return main;
	}
	async render() {
		for (const tab of ['media', 'accounts', 'chat']) await this.main.renderOptions(tab, 'main');
		return element('form');
	}
}

const bindings = {
	E: element, L: {resource: x => x, toArray: v => v || []},
	document: {createElementNS: (_, tag) => element(tag), createDocumentFragment: () => element('fragment')},
	window: {addEventListener() {}}, requestAnimationFrame() {},
	uci, form: {Map: Form}, widgets: {}, ui: {}, poll: {add(fn) { poller = fn; }},
	rpc: {declare({method}) { return async () => {
		calls.push(method);
		if (method === 'status') return status;
		if (method === 'diagnose') return diagnostic;
		if (method === 'comments') return {session: status.session, feed: 'one', rows: [{at: 1, text: '<plain>'}]};
		return {};
	}; }},
	baseclass: {extend: x => x}, view: {extend: x => x}
};
function load(file) {
	const body = fs.readFileSync(path.join(root, file + '.js'), 'utf8');
	return new Function(...Object.keys(bindings), body)(...Object.values(bindings));
}

async function test() {
	for (const name of ['setup', 'studio', 'accounts']) bindings[name] = load('consolelive/' + name);
	const page = load('view/consolelive');
	const view = await page.render([status, {}, true]);
	assert.deepEqual(fields.get('mode').choices, ['rtmp', 'http', 'studio', 'lan']);
	assert.equal(fields.get('mode').default, undefined);
	const scope = fields.get('http_scope');
	const limit = fields.get('http_limit');
	assert.deepEqual(scope.choices, ['device', 'subnet']);
	assert.equal(scope.default, 'device');
	assert.deepEqual(scope.deps, [['mode', 'http'], [{mode: 'studio', preview: '1'}]]);
	assert.deepEqual(fields.get('pc').deps, [['mode', 'lan'], [{mode: 'http', http_scope: 'device'}],
		[{mode: 'studio', preview: '1', http_scope: 'device'}]]);
	assert.deepEqual(limit.deps, [[{mode: 'http', http_scope: 'subnet'}],
		[{mode: 'studio', preview: '1', http_scope: 'subnet'}]]);
	assert.equal(limit.default, '8');
	for (const n of ['1', '8', '32']) assert.equal(limit.validate('main', n), true);
	for (const n of ['', '0', '01', '33', '2.5', '-2']) assert.notEqual(limit.validate('main', n), true);
	assert.deepEqual([...fields.values()].filter(f => f.tab === 'chat').map(f => f.option),
		['bili_chat', 'bili_profile', 'ext_chat', 'ext_chat_key', 'ps5_chat', 'blocked']);
	assert.equal(fields.get('ps5_chat').default, '0');
	assert.deepEqual(fields.get('ps5_chat').deps,
		[[{ps5_redirect: '1', bili_chat: '1'}], [{ps5_redirect: '1', ext_chat: '1'}]]);
	assert.deepEqual(fields.get('blocked').deps, [['bili_chat', '1'], ['ext_chat', '1']]);
	assert.deepEqual(fields.get('ext_chat_key').deps, [['ext_chat', '1']]);
	assert.deepEqual(fields.get('bili_profile').choices, ['', 'mine']);
	assert.deepEqual(fields.get('approved').deps, [['enabled', '1']]);
	assert.equal(fields.get('approved').retain, true);
	values.enabled = '0';
	await fields.get('mode').parse('main');
	await fields.get('approved').parse('main');
	assert.equal(fields.get('approved').validate('main', '1'), true);
	values.enabled = '1';
	await assert.rejects(fields.get('mode').parse('main'), /请选择输出方式/);
	await assert.rejects(fields.get('approved').parse('main'), /授权确认/);
	values.mode = 'http';
	await fields.get('mode').parse('main');
	assert.equal(typeof fields.get('approved').validate('main', '1'), 'string');
	values.approved = values.bili_chat = '1';
	await fields.get('approved').parse('main');
	assert.equal(fields.get('approved').validate('main', '1'), true);
	assert.equal(fields.get('bili_profile').validate('main', 'mine'), true);
	assert.notEqual(fields.get('bili_profile').validate('main', 'other'), true);
	assert.notEqual(fields.get('publisher').validate('main', '203.0.113.2'), true);
	assert.equal(fields.get('publisher').validate('main', '192.168.1.2'), true);
	assert.match(fields.get('publisher').description, /PS5 的固定局域网 IP/);
	assert.deepEqual(fields.get('ps5_redirect').choices, ['1', '0']);
	assert.equal(fields.get('ps5_redirect').default, '1');
	delete values.publisher;
	values.enabled = '0';
	values.ps5_redirect = '0';
	assert.equal(fields.get('ps5_redirect').cfgvalue('main'), '1');
	values.publisher = '192.168.1.2';
	assert.equal(fields.get('ps5_redirect').cfgvalue('main'), '0');
	values.ps5_redirect = '1';
	assert.equal(fields.get('ps5_redirect').cfgvalue('main'), '1');
	assert.equal(calls.includes('account'), false);
	const dashboard = view.children[1];
	const header = dashboard.children[0];
	const video = header.children[1].children[0];
	const diagnosis = dashboard.children[1].children[0];
	const ingest = dashboard.children[2];
	const playback = dashboard.children[3];
	const chat = dashboard.lastElementChild;
	assert.equal(ingest.hidden, true);
	assert.equal(playback.hidden, true);
	const input = 'rtmp://192.168.1.1:11935/app';
	const link = 'http://192.168.1.1:18080/live/test.flv';
	status = {state: 'waiting', enabled: true, ingest: input, address: link, clients: 0, reuse_link: true};
	await poller();
	assert.match(video.textContent, /等待.*RTMP/);
	assert.equal(ingest.children[1].hidden, false);
	assert.equal(ingest.children[2].hidden, false);
	assert.match(ingest.children[0].textContent, /请勿在 PS5 上选择 Twitch 开播/);
	status = {...status, ps5_redirect: true};
	await poller();
	assert.equal(video.textContent, '等待 PS5 播送');
	assert.equal(ingest.hidden, false);
	assert.equal(ingest.children[1].hidden, true);
	assert.equal(ingest.children[2].hidden, true);
	assert.match(ingest.children[0].textContent, /已开启 PS5 原生播送接收/);
	assert.match(ingest.children[0].textContent, /Twitch/);
	assert.match(playback.children[0].textContent, /预留.*收到视频后/);
	assert.equal(playback.children[1].value, link);
	await header.lastElementChild.click();
	const report = () => diagnosis.children.map(node => node.textContent).join(' ');
	assert.match(report(), /11935.*0 个.*PS5 仍可能在对外直播/);
	await header.lastElementChild.click();
	diagnostic.matched = 42;
	await header.lastElementChild.click();
	assert.match(report(), /42 个/);
	assert.doesNotMatch(report(), /计数为零/);
	await header.lastElementChild.click();
	diagnostic.mode = '';
	await header.lastElementChild.click();
	assert.match(report(), /请选择输出方式/);
	assert.doesNotMatch(report(), /等待推流/);
	status = {state: 'streaming', ingest: input, session: 'a', feed: 'one',
		address: link, clients: 2, http_scope: 'subnet', http_limit: 8,
		chat: 'ready', count: 1, filtered: 0, enabled: true};
	await poller();
	assert.equal(video.textContent, '已收到视频');
	assert.equal(ingest.hidden, false);
	assert.equal(ingest.children[1].hidden, false);
	assert.doesNotMatch(ingest.children[0].textContent, /Twitch/);
	assert.doesNotMatch(playback.children[0].textContent, /预留/);
	assert.equal(ingest.children[1].value, status.ingest);
	assert.equal(playback.hidden, false);
	assert.equal(playback.children[1].value, status.address);
	assert.match(playback.children[0].textContent, /整个所选局域网\s+2\/8 个播放连接/);
	status = {...status, ps5_redirect: true, ps5_chat: true, irc: 'ready', irc_clients: 1};
	await poller();
	assert.match(header.children[1].children[1].textContent, /PS5 弹幕已连接/);
	assert.equal(ingest.hidden, true);
	assert.equal(playback.hidden, false);
	assert.equal(chat.hidden, false);
	assert.match(chat.lastElementChild.children[0].children[0].textContent, /<plain>$/);
	status = {state: 'stopped', chat: 'off'};
	await poller();
	assert.equal(ingest.hidden, true);
	assert.equal(playback.hidden, true);
	assert.equal(playback.children[1].value, '');
	assert.equal(chat.hidden, true);
	assert.equal(chat.lastElementChild.textContent, '');
	assert.equal(calls.filter(c => c === 'comments').length, 1);
	await page.render([status, {}, false]);
	assert.equal(page.handleSave, null);
	assert.equal(calls.some(c => c === 'control' || c === 'account'), false);
	console.log('LuCI contract passed for settings, authorization, local display and read-only mode');
}
test().catch(error => { console.error(error); process.exitCode = 1; });
