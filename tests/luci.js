'use strict';
// Offline LuCI contract test. Neither a live rpcd connection nor real credentials are needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
// Exercise existing Chinese contracts with the same singular catalog as the APK.
const catalog = fs.readFileSync(path.join(__dirname, '../locales/zh_Hans/consolelive.po'), 'utf8');
const translations = Object.fromEntries(Array.from(catalog.replace(/"\r?\n"/g, '')
	.matchAll(/^msgid (".+")\r?\nmsgstr (".+")$/gm), m => [JSON.parse(m[1]), JSON.parse(m[2])]));
const root = process.argv[2] || path.join(__dirname, '../htdocs/luci-static/resources');
const fields = new Map();
const values = {};
const calls = [];
let status = {state: 'stopped', enabled: false, chat: 'off'};
const diagnostic = {enabled: true, configured: true, neighbor: true, ffmpeg: true, ucode: true, openssl: true,
	mode: 'http', port: 'listening', matched: 0, memory: 128};
let poller, rejectVolume = false;

String.prototype.format = function(...args) {
	return this.replace(/%[ds]/g, () => String(args.shift()));
};
function element(name, attrs = {}, content = []) {
	const children = Array.isArray(content) ? content : [content];
	assert(!children.includes(undefined), 'unknown layout field in ' + name);
	return {
		name, attrs, children, min: attrs.min, max: attrs.max, value: attrs.value || '', hidden: 'hidden' in attrs, dataset: {}, style: {setProperty(key, value) { this[key] = value; }}, classList: {add() {}, contains() { return false; }},
		get lastElementChild() { return this.children.at(-1); },
		get textContent() { return this.text ?? (name === 'output' ? this.children.map(n => n.textContent).join('') : undefined); },
		set textContent(value) { this.text = value; this.children = []; },
		setAttribute(key, value) { this.attrs[key] = value; },
		removeAttribute(key) { delete this.attrs[key]; },
		hasAttribute(key) { return key in this.attrs; },
		append(...nodes) { assert(!nodes.includes(undefined)); this.children.push(...nodes); },
		appendChild(node) { this.children.push(node); },
		prepend(...nodes) { this.children.unshift(...nodes); },
		replaceChildren(...nodes) { delete this.text; this.children = nodes; },
		querySelector() { return null; }, querySelectorAll() { return []; }, closest() { return null; },
		addEventListener(event, handler) { if (['click', 'input', 'change', 'toggle'].includes(event)) this[event] = handler; },
		getContext() { return null; }
	};
}
const uci = {
	load: async () => {}, get: (_, id, key) => key === 'kind' && id === 'mine' ? 'bili' : values[key],
	sections: () => [{'.name': 'mine', kind: 'bili'}, {'.name': 'other', kind: 'douyin'}]
};

function field(type, name, title, description) {
	const entry = { option: name, title, description, keylist: [], deps: [],
		get choices() { return this.keylist; },
		value(key) { this.keylist.push(key); }, depends(...args) { this.deps.push(args); },
		renderWidget() {}, isActive() { return true; }, parse() {}, write() {},
		formvalue() { return values[name]; }, cfgvalue() { return values[name]; }
	};
	if (name === '_targets') {
		entry.subsection = { children: [], option(...args) {
			const child = field(...args);
			this.children.push(child);
			return child;
		}, render() {}, renderMoreOptionsModal() {},
			renderSectionAdd() {}, handleAdd() {}, handleModalCancel() {} };
	}
	return entry;
}

class Form {
	section() {
		const main = { map: this, checkDepends() {}, tab() {}, option: field,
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
		const tabs = [];
		for (const tab of ['media', 'accounts', 'chat']) tabs.push(await this.main.renderOptions(tab, 'main'));
		return element('form', {}, tabs);
	}
}

const bindings = {
	_: text => { assert.ok(Object.hasOwn(translations, text), text); return translations[text]; },
	E: element, L: {hasViewPermission: () => true, resource: x => x, toArray: v => v || [], url: (...parts) => '/' + parts.join('/')},
	document: {documentElement:{lang:'zh-cn'}, body:{className:''},
		createElementNS: (_, tag) => element(tag), createDocumentFragment: () => element('fragment')},
	window: {addEventListener() {}}, requestAnimationFrame() {},
	uci, form: {Map: Form}, widgets: {}, ui: {}, poll: {add(fn) { poller = fn; }},
	rpc: {declare({method}) { return async (level) => {
		calls.push(method);
		if (method === 'volume') {
			if (rejectVolume) return {ok:false,error:'pending'};
			status.volume = level;
			return {ok:true,level};
		}
		if (method === 'status') return status;
		if (method === 'diagnose') return diagnostic;
		if (method === 'comments') return {session: status.session, feed: 'one', rows: [{at: 1, text: '<plain>'}]};
		return {};
	}; }},
	baseclass: {extend: x => x}, view: {extend: x => x}
};
function load(file, context = bindings) {
	const body = fs.readFileSync(path.join(root, file + '.js'), 'utf8');
	return new Function(...Object.keys(context), body)(...Object.values(context));
}

async function saveRetryTest() {
	const writes = [];
	const data = {
		set(...args) { writes.push(['set', ...args]); },
		unset(...args) { writes.push(['unset', ...args]); },
		save() { assert.equal(this, data); }
	};
	const map = { data, async parse(valid) {
		if (!valid) {
			this.data.set('consolelive', 'main', 'mode', 'lan');
			this.data.set('consolelive', 'main', 'http_scope', 'subnet');
			this.data.unset('consolelive', 'main', 'pc');
			throw new Error('missing receiver');
		}
		// The user switched back to the saved mode and scope. LuCI only
		// writes changed fields, so a failed attempt must leave no edits.
		this.data.set('consolelive', 'main', 'reuse_link', '1');
	} };
	bindings.setup.layout({ map, checkDepends() {}, renderOptions() {} });
	await assert.rejects(map.parse(false), /missing receiver/);
	assert.equal(map.data, data);
	assert.deepEqual(writes, []);
	await map.parse(true).then(map.data.save.bind(map.data));
	assert.deepEqual(writes, [['set', 'consolelive', 'main', 'reuse_link', '1']]);
}

async function connectAccessTest() {
	for (const [menu, read, write, expected] of [
		[false, true, true, 'allowed'], [true, true, true, 'allowed'],
		[true, true, false, 'denied'], [false, true, false, 'denied'],
		[null, true, true, 'denied'], [false, false, true, 'denied'],
		[false, true, 'offline', 'unavailable'], [false, 'offline', true, 'unavailable'],
		[false, true, undefined, 'unavailable'], [false, true, '1', 'unavailable']
	]) {
		const checked = [];
		let loads = 0, transfers = 0;
		const context = {
			...bindings, L:{...bindings.L, hasViewPermission:() => menu},
			window:{location:{hash:'#connect', protocol:'https:', origin:'https://router.example'},
				addEventListener() {}, removeEventListener() {}, opener:{
					postMessage(msg, origin, ports) {
						assert.equal(origin, 'https://router.example');
						if (msg.blocked) return assert.equal(ports, undefined);
						transfers++;
						ports[0].postMessage({allowed:true});
						ports[0].close();
					}
				}},
			uci:{load:async () => { loads++; }, get:() => ({}), changes:async () => ({})},
			rpc:{declare:({object, method, filter, reject}) => async (scope, config, action) => {
				if (method === 'status') return {state:'waiting'};
				if (method !== 'access') return {};
				assert.deepEqual([object, scope, config], ['session', 'uci', 'consolelive']);
				checked.push(action);
				const permission = action === 'read' ? read : write;
				if (permission === 'offline') throw new Error('unavailable');
				assert.equal(reject, true);
				return filter({access:permission});
			}}
		};
		context.window.top = context.window;
		context.connection = load('consolelive/connection', context);
		const view = load('view/consolelive', context);
		const result = await view.load();
		assert.equal(transfers, Number(expected === 'allowed'), 'menu=' + menu + ', config write=' + write);
		assert.equal(result[3]?.[expected], true);
		assert.equal(loads, Number(menu !== null && read === true));
		assert.deepEqual(checked, menu === null ? [] : read === true ? ['read', 'write'] : ['read']);
	}
}

async function connectionFooterTest() {
	for (const filled of [true, false]) {
		let finish, actions;
		const view = load('view/consolelive', {
			...bindings, history:{replaceState() {}}, location:{pathname:'/', search:''},
			connection:{review(offer, initial, callback) { finish = callback; return element('div'); }}
		});
		const region = await view.render([{state:'waiting'}, {}, true, {}]);
		const map = element('form'), footer = element('fragment');
		// LuCI derives write access from the mounted form when it creates the buttons.
		view.super = method => {
			assert.equal(method, 'addFooter');
			assert.equal(region.children[0], map);
			return footer;
		};
		region.after = node => { assert.equal(actions, undefined); actions = node; };
		assert.equal(view.addFooter().children.length, 0);
		view.render = async () => map;
		await finish(filled, filled ? 'chat' : undefined);
		assert.equal(actions, footer);
	}
}

async function chatChoiceTest(offer, main, writable) {
	const draft = {};
	const data = {
		get: () => main, sections: () => [], changes: async () => ({}),
		set(config, id, name, value) {
			assert.equal(config, 'consolelive');
			assert.equal(id, 'main');
			draft[name] = value;
		}
	};
	const { review } = load('consolelive/connection', {
		...bindings, uci:data, window:{addEventListener() {}, removeEventListener() {}},
		L:{...bindings.L,hasViewPermission:() => false},
		rpc:{declare:({filter}) => async (scope, config, action) => filter({access:action === 'read' || writable})}
	});
	const done = [];
	const page = review(offer, {state:'waiting'}, (...args) => done.push(args));
	const [next, cancel] = page.lastElementChild.children;
	try {
		// An existing service supplies the credentials. Only ask which
		// capabilities to use, with neither selected on the user's behalf.
		const walk = node => typeof node === 'object' ? [node, ...node.children.flatMap(walk)] : [];
		const inputs = walk(page).filter(n => n.name === 'input');
		assert.deepEqual(inputs.map(n => n.attrs.type), ['checkbox', 'checkbox']);
		assert.ok(inputs.every(n => !n.checked && !('checked' in n.attrs)));
		assert.ok(next.disabled);
		assert.deepEqual(draft, {});
		const choice = walk(page).find(n => n.name === 'label' && n.children.includes('接收弹幕'));
		const chat = choice.children[0];
		chat.checked = true;
		chat.change();
		assert.ok(!next.disabled);
		assert.deepEqual(draft, {});
		await next.click();
		if (!writable) {
			assert.deepEqual(done, []);
			assert.deepEqual(draft, {});
			assert.ok(chat.disabled && next.hidden);
			assert.match(walk(page).find(n => n.attrs.role === 'alert').textContent, /无法修改直播管理设置/);
			return;
		}
		assert.deepEqual(done, [[true, 'chat']]);
		assert.deepEqual(draft, {ext_chat:'1', ext_chat_key:offer.chat,
			ext_chat_ref:offer.ref, ext_chat_label:offer.label});
	} finally {
		if (!next.hidden) cancel.click();
	}
}

async function connectionsTest() {
	const { plan, fill, receive } = bindings.connection;
	const offer = {ref:'a'.repeat(24), label:'Room 1', port:18087, video:'v'.repeat(48), chat:'c'.repeat(64)};
	const relay = {approved:'1', enabled:'1', mode:'http', http_scope:'device', ps5_chat:'0', bili_chat:'1'};
	await chatChoiceTest(offer, relay, true);
	await chatChoiceTest(offer, relay, false);
	const endpoint = 'http://127.0.0.1:18087';
	const invalid = [{ref:'abc'}, {ref:[offer.ref]}, {video:'bad'}, {chat:offer.video}, {label:'<script>'},
		{label:'\u202eExample'}, {label:' '.repeat(49)}, {port:'18087'}, {port:1023}, {port:65536},
		{video:null, chat:null}, {chat:'x'.repeat(257)}, {replaces:offer.ref}, {replaces:''}, {replaces:[offer.ref]}];
	for (const bad of invalid) assert.ok(plan({...offer,...bad}, relay, []).error);
	const videoOnly = plan({...offer, chat:null}, relay, []);
	const chatOnly = plan({...offer, video:null, port:null}, relay, []);
	assert.ok(videoOnly.video && !videoOnly.chat);
	assert.ok(chatOnly.chat && !chatOnly.video);
	const target = {'.name':'slot', label:'Saved', enabled:'1', kind:'external', broker:endpoint,
		service_ref:offer.ref, broker_key:offer.video};
	const saved = {...relay, mode:'studio', ext_chat:'1', ext_chat_ref:offer.ref, ext_chat_key:offer.chat};
	const paired = plan(offer, saved, [target]);
	assert.ok(paired.videoDone && paired.chatDone);
	assert.ok(plan(offer, relay, Array(8).fill({})).videoError);
	assert.ok(plan(offer, relay, [{enabled:'1', kind:'rtmp'}]).videoError);
	for (const mode of ['lan', 'rtmp', 'invalid']) {
		const blocked = plan(offer, {...relay,mode}, []);
		assert.ok(blocked.videoError && !blocked.chatError);
	}
	for (const overrides of [{service_ref:'f'.repeat(24)}, {broker_key:'k'.repeat(32)}, {broker:'https://different.example'}])
		assert.ok(plan(offer, relay, [{...target, ...overrides}]).videoError);
	assert.ok(plan(offer, relay, [target, target]).videoError);
	const conflict = plan(offer, {...relay, ext_chat_key:'k'.repeat(32)}, []);
	assert.ok(conflict.chatError && !conflict.videoError);
	const draft = {};
	const data = {
		get: (_, id) => draft[id],
		add: (_, kind, id) => { assert.equal(kind, 'target'); draft[id] = {}; return id; },
		set: (config,id,key,v) => { assert.equal(config,'consolelive'); (draft[id] ??= {})[key] = v; }
	};
	fill(data, saved, offer, paired, true, true);
	const change = {...offer, label:'Room 2', ref:'d'.repeat(24), replaces:offer.ref,
		video:'r'.repeat(48), chat:'s'.repeat(64)};
	const replace = plan(change, saved, [target]);
	assert.ok(replace.replaceChat && !replace.chatError && replace.replaceVideo && !replace.videoError);
	assert.ok(plan(change, saved, [{...target, broker:'http://127.0.0.1:12555'}]).videoError);
	assert.ok(plan(change, saved, [{...target, service_ref:undefined}]).videoError);
	assert.ok(plan(change, {...saved, ext_chat_ref:undefined}, [target]).chatError);
	const unknown = plan({...change,replaces:'e'.repeat(24)}, saved, [target]);
	assert.ok(unknown.videoError && unknown.chatError);
	fill(data, saved, change, replace, false, false);
	fill(data, saved, change, unknown, true, true);
	assert.deepEqual(draft, {});
	fill(data, saved, change, replace, false, true);
	assert.deepEqual(draft, {main:{ext_chat:'1', ext_chat_label:change.label, ext_chat_ref:change.ref, ext_chat_key:change.chat}});
	delete draft.main;
	fill(data, saved, change, replace, true, false);
	assert.deepEqual(draft.main, {mode:'studio', approved:'0'});
	assert.equal(draft.slot.service_ref, change.ref);
	assert.equal(draft.slot.label, change.label);
	assert.equal(draft.slot.broker_key, change.video);
	delete draft.main;
	delete draft.slot;
	const review = plan({...offer,url:'https://unused.example'}, relay, []);
	fill(data, relay, offer, review, false, false);
	assert.deepEqual(draft, {});
	fill(data, relay, offer, review, false, true);
	assert.equal(draft.main.ext_chat_key, offer.chat);
	assert.equal(draft.main.ext_chat_ref, offer.ref);
	assert.equal(draft.main.ext_chat,'1');
	assert.ok(!('approved' in draft.main) && !('mode' in draft.main));
	delete draft.main;
	fill(data, relay, offer, conflict, true, true);
	assert.deepEqual(draft.main, {mode:'studio', approved:'0', preview:'1'});
	assert.equal(draft['service_'+offer.ref].broker, endpoint);
	assert.equal(draft['service_'+offer.ref].broker_key, offer.video);
	assert.throws(() => fill(data, relay, offer, review, true, true), /conflict/);
	assert.equal(bindings.setup.services({
		get: (_,id,k) => saved[k], sections: () => [target]
	}).video.length, 1);
	const win = bindings.window;
	assert.equal(receive(),null);
	win.location = {hash:'#connect',protocol:'http:',origin:'http://router.example'};
	assert.ok(receive().error);
	win.location = {hash:'#connect',protocol:'https:',origin:'https://router.example'};
	assert.ok(receive().error);
	win.opener = { postMessage(m,origin,ports) {
		assert.deepEqual(m,{type:'consolelive:settings:1'});
		assert.equal(origin,win.location.origin);
		ports[0].postMessage(offer);
		ports[0].close();
	} };
	assert.ok(receive().error); // embedded page
	win.top = win;
	win.removeEventListener = () => {};
	assert.deepEqual(await receive(),offer);
	for (const k of ['location','opener','top','removeEventListener']) delete win[k];
}

function checkWebsite(page, chinese = true) {
	const links = page.children.filter(n => n.attrs.class === 'cl-website');
	assert.equal(links.length, 1);
	const [link] = links;
	assert.equal(link.name, 'a');
	assert.equal(link.attrs.href, 'https://arjenzhou.com/consolelive/' + (chinese ? '' : 'en/'));
	assert.equal(link.attrs.target, '_blank');
	assert.equal(link.attrs.rel, 'noopener noreferrer');
	assert.equal(link.children[0], chinese ? '项目主页' : 'Project website');
	assert.equal(link.attrs['aria-label'], chinese ? '项目主页（在新标签页中打开）' : 'Project website (opens in a new tab)');
}

async function test() {
	for (const name of ['setup', 'studio', 'accounts', 'connection']) bindings[name] = load('consolelive/' + name);
	for (const [lang, className, suffix] of [
		['zh', '', ''], ['ZH_Hans', '', ''], ['zh-TW', '', ''], ['', 'theme lang_zh-cn', ''],
		['en-US', 'lang_zh-cn', 'en/'], ['de', '', 'en/'], ['zhx', '', 'en/'], ['', '', 'en/']
	]) {
		const document = { documentElement:{lang}, body:{className} };
		const link = load('consolelive/setup', {...bindings, document}).projectLink();
		assert.equal(link.attrs.href, 'https://arjenzhou.com/consolelive/' + suffix);
	}
	await connectAccessTest();
	await connectionFooterTest();
	await connectionsTest();
	await saveRetryTest();
	const page = load('view/consolelive');
	const readonly = await page.load();
	assert.equal(readonly[2], false);
	assert.ok(!calls.includes('getHostHints'));
	const view = await page.render([status, {}, true]);
	checkWebsite(view);
	const mode = fields.get('mode');
	const direct = fields.get('_direct');
	assert.deepEqual(mode.choices, ['http', 'rtmp', 'studio']);
	assert.equal(mode.default, 'http');
	assert.equal(mode.rmempty, false);
	assert.equal(mode.forcewrite, true);
	assert.deepEqual(direct.deps, [['mode', 'http'], ['mode', 'lan']]);
	for (const saved of [undefined, 'http', 'lan', 'rtmp', 'studio']) {
		values.mode = saved;
		assert.equal(direct.load('main'), saved === 'lan' ? '1' : '0');
	}
	values.mode = 'http';
	values._direct = '0';
	assert.equal(mode.formvalue('main'), 'http');
	values._direct = '1';
	assert.equal(mode.formvalue('main'), 'lan');
	values.enabled = '1';
	status.http_installed = false;
	assert.equal(mode.validate('main', 'http'), true);
	for (const other of ['rtmp', 'studio']) {
		values.mode = other;
		assert.equal(mode.formvalue('main'), other);
	}
	values._direct = '0';
	assert.notEqual(mode.validate('main', 'http'), true);
	delete status.http_installed;
	delete values.mode;
	delete values.enabled;
	const scope = fields.get('http_scope');
	const limit = fields.get('http_limit');
	assert.deepEqual(scope.choices, ['device', 'subnet']);
	assert.equal(scope.default, 'device');
	assert.equal(scope.retain, true);
	assert.deepEqual(scope.deps, [['mode', 'http'], [{mode: 'studio', preview: '1'}]]);
	assert.deepEqual(fields.get('pc').deps, [['mode', 'lan'], [{mode: 'http', http_scope: 'device'}],
		[{mode: 'studio', preview: '1', http_scope: 'device'}]]);
	assert.deepEqual(limit.deps, [[{mode: 'http', http_scope: 'subnet'}],
		[{mode: 'studio', preview: '1', http_scope: 'subnet'}]]);
	assert.equal(limit.default, '8');
	for (const n of ['1', '8', '32']) assert.equal(limit.validate('main', n), true);
	for (const n of ['', '0', '01', '33', '2.5', '-2']) assert.notEqual(limit.validate('main', n), true);
	assert.deepEqual([...fields.values()].filter(f => f.tab === 'chat').map(f => f.option),
		['bili_chat', 'bili_profile', 'ext_chat', 'ext_chat_key', 'ps5_chat', 'ps5_names', 'blocked']);
	assert.equal(fields.get('ps5_chat').default, '0');
	assert.equal(fields.get('ps5_names').default, '0');
	assert.deepEqual(fields.get('ps5_names').deps, [[{ps5_redirect:'1',ps5_chat:'1',ext_chat:'1'}]]);
	assert.deepEqual(fields.get('bili_chat').deps, []);
	assert.deepEqual(fields.get('ext_chat').deps, []);
	assert.deepEqual(fields.get('bili_profile').deps, [['bili_chat', '1']]);
	assert.equal(fields.get('bili_profile').title, '开放平台应用');
	assert.equal(fields.get('ext_chat_key').rmempty, false);
	assert.equal(fields.get('ext_chat_key').retain, true);
	values.ext_chat = '1';
	assert.notEqual(fields.get('ext_chat_key').validate('main', ''), true);
	assert.equal(fields.get('ext_chat_key').validate('main', 'x'.repeat(32)), true);
	values.ext_chat = '0';
	assert.equal(fields.get('ext_chat_key').validate('main', ''), true);
	assert.equal(fields.has('dy_client'), false);
	assert.deepEqual(fields.get('_playback').deps, scope.deps);
	assert.deepEqual(fields.get('_ingest').deps, [['ps5_redirect', '0']]);
	assert.deepEqual(fields.get('_ps5_hint').deps, [['ps5_redirect', '1']]);
	const target = fields.get('_targets').subsection;
	const original = target.children.find(f => f.option === 'kind');
	const auto = target.children.find(f => f.option === 'enabled');
	const config = {kind: 'bili'};
	auto.map = {lookupOption() {}, data: {get: (_, id, key) => config[key]}};
	values.enabled = '1';
	assert.match(auto.validate('mine'), /业务码和分区/);
	config.biz_code = 'sample';
	assert.notEqual(auto.validate('mine'), true);
	config.area = '123';
	assert.equal(auto.validate('mine'), true);
	config.area = '';
	values.enabled = '0';
	assert.equal(auto.validate('mine'), true);
	delete values.enabled;
	for (const saved of ['rtmp', 'douyin', undefined]) {
		const type = field(null, 'kind');
		type.keylist = original.keylist;
		target.addModalOptions.call({map: {data: {get: () => saved}}},
			{children: [type]}, 'profile');
		assert.equal(type.choices.includes('douyin'), saved === 'douyin');
		assert.ok(type.choices.includes('external'));
		assert.ok(original.choices.includes('douyin'));
	}
	// Keep even partial website settings available for correction or removal.
	values.dy_redirect = 'https://example.invalid/oauth';
	const partial = bindings.accounts.settings({}, {taboption: (_, ...args) => field(...args)});
	assert.ok(partial.dy_secret.password && partial.dy_client && partial.dy_redirect);
	delete values.dy_redirect;
	assert.deepEqual(fields.get('ps5_chat').deps, [['ps5_redirect', '1']]);
	assert.deepEqual(fields.get('blocked').deps, [['bili_chat', '1'], ['ext_chat', '1'], [{ps5_redirect:'1', ps5_chat:'1'}]]);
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
	assert.match(fields.get('publisher').description, /固定 IP/);
	assert.deepEqual(fields.get('ps5_redirect').choices, ['1', '0']);
	assert.equal(fields.get('ps5_redirect').default, '1');
	assert.equal(fields.get('ps5_redirect').forcewrite, true);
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
	const ingest = fields.get('_ingest').renderWidget();
	const playback = fields.get('_playback').renderWidget();
	const ps5Hint = fields.get('_ps5_hint').renderWidget();
	const [serverRow, serverNote] = ingest.children;
	const [playRow, playNote] = playback.children;
	const [address, copy] = playRow.children;
	const chat = dashboard.lastElementChild;
	assert.equal(dashboard.children.includes(ingest), false);
	assert.equal(dashboard.children.includes(playback), false);
	assert.equal(serverRow.hidden, true);
	assert.equal(playRow.hidden, true);
	const input = 'rtmp://192.168.1.1:11935/app';
	const link = 'http://192.168.1.1:18080/live/test.flv';
	status = {state: 'waiting', enabled: true, ingest: input, address: link, clients: 0, reuse_link: true};
	await poller();
	assert.match(video.textContent, /等待.*RTMP/);
	assert.equal(serverRow.hidden, false);
	assert.equal(serverRow.children[0].value, input);
	assert.match(serverNote.textContent, /请勿在 PS5 上选择 Twitch 开播/);
	status = {...status, ps5_redirect: true, chat: 'waiting'};
	await poller();
	assert.equal(video.textContent, '等待 PS5 播送');
	assert.equal(header.children[1].children[1].hidden, true);
	assert.equal(serverRow.hidden, true);
	assert.equal(serverRow.children[0].value, '');
	assert.match(ps5Hint.textContent, /播送 → Twitch/);
	assert.match(playNote.textContent, /开播后用 VLC/);
	assert.equal(address.value, link);
	assert.equal(copy.textContent, '复制链接');
	await header.lastElementChild.click();
	const report = () => diagnosis.children.map(node => node.textContent).join(' ');
	assert.match(report(), /尚未收到连接.*PS5 仍可能在对外直播/);
	await header.lastElementChild.click();
	diagnostic.matched = 42;
	await header.lastElementChild.click();
	assert.doesNotMatch(report(), /11935|1935|6667|42 个/);
	assert.doesNotMatch(report(), /计数为零/);
	await header.lastElementChild.click();
	diagnostic.mode = 'studio';
	diagnostic.openssl = false;
	await header.lastElementChild.click();
	assert.match(report(), /缺少安全连接组件，请重新安装 ConsoleLive/);
	assert.doesNotMatch(report(), /Python/);
	await header.lastElementChild.click();
	diagnostic.mode = 'http';
	await header.lastElementChild.click();
	assert.doesNotMatch(report(), /安全连接组件|Python/);
	await header.lastElementChild.click();
	diagnostic.openssl = true;
	diagnostic.mode = '';
	await header.lastElementChild.click();
	assert.match(report(), /请选择输出方式/);
	assert.doesNotMatch(report(), /等待推流/);
	status = {state: 'streaming', ingest: input, session: 'a', feed: 'one',
		address: link, clients: 2, http_scope: 'subnet', http_limit: 8,
		chat: 'ready', count: 1, filtered: 0, enabled: true};
	await poller();
	assert.equal(video.textContent, '已收到视频');
	assert.equal(serverRow.hidden, false);
	assert.equal(serverRow.children[0].value, status.ingest);
	assert.equal(playRow.hidden, false);
	assert.equal(address.value, status.address);
	assert.match(playNote.textContent, /链接停播后失效。\n当前整个所选局域网可看，已连接 2\/8/);
	assert.match(header.children[1].children[1].textContent, /^弹幕已连接/);
	status = {...status, ps5_redirect: true, ps5_chat: true, irc: 'ready', irc_clients: 1};
	await poller();
	assert.match(header.children[1].children[1].textContent, /PS5 聊天已连接/);
	assert.equal(ps5Hint.hidden, true);
	assert.equal(serverRow.hidden, true);
	assert.equal(playRow.hidden, false);
	assert.equal(chat.hidden, false);
	assert.match(chat.lastElementChild.children[0].children[0].textContent, /<plain>$/);
	status = {state: 'stopped', chat: 'off'};
	await poller();
	assert.equal(serverRow.hidden, true);
	assert.equal(playRow.hidden, true);
	assert.equal(address.value, '');
	assert.equal(chat.hidden, true);
	assert.equal(chat.lastElementChild.textContent, '');
	assert.equal(calls.filter(c => c === 'comments').length, 1);
	const form = view.children.find(n => n.name === 'form');
	const [media, accounts, chatTab] = form.children;
	const columns = media.children.findIndex(n => n.attrs?.class === 'cl-columns');
	const volume = media.children[columns - 1].children[0];
	assert.equal(volume.attrs.class, 'cl-volume');
	const hasVolume = n => n?.attrs?.class === 'cl-volume' || !!n?.children?.some(hasVolume);
	assert(!view.children.some(n => n !== form && hasVolume(n)) && !hasVolume(accounts) && !hasVolume(chatTab));
	assert.equal(volume.hidden, true);
	status = {...status, enabled:true, state:'streaming', volume:100, audio_volume:100};
	await poller();
	assert.equal(volume.hidden, false);
	const [, slider, amount, reset, note] = volume.children;
	assert.equal(reset.disabled, true);
	assert.equal(amount.textContent, '100%');
	assert.equal(slider.style['--cl-level'], '20%');
	for (const level of [120, 150]) {
		slider.value = String(level);
		slider.input();
		slider.change();
	}
	await poller();
	assert.equal(slider.value, '150');
	await new Promise(resolve => setTimeout(resolve, 350));
	assert.equal(calls.filter(c => c === 'volume').length, 1);
	assert.equal(status.volume, 150);
	await poller();
	assert.match(note.textContent, /应用/);
	status.audio_volume = -1;
	await poller();
	assert.match(note.textContent, /保留原声/);
	rejectVolume = true;
	await reset.click();
	assert.match(note.textContent, /待处理/);
	assert.equal(slider.value, '150');
	rejectVolume = false;
	await reset.click();
	assert.equal(status.volume, 100);
	assert.equal(reset.disabled, true);
	const ro = await page.render([{...status, address:link}, {}, false]);
	assert(!hasVolume(ro));
	checkWebsite(ro);
	const readonlyLink = ro.children.find(n => n.attrs.class === 'cl-readonly').children[1];
	assert.equal(readonlyLink.hidden, false);
	assert.equal(readonlyLink.children[1].children[0].children[0].value, link);
	await poller();
	assert.equal(readonlyLink.hidden, true);
	assert.equal(readonlyLink.children[1].children[0].children[0].value, '');
	assert.equal(page.handleSave, null);
	assert.equal(calls.some(c => c === 'control' || c === 'account'), false);
	await panelTest();
	await pairingCodeTest();
	console.log('LuCI contract passed for settings, authorization, local display and read-only mode');
}

async function pairingCodeTest() {
	const viewer = path.resolve(root, '../../livepanel');
	const html = fs.readFileSync(path.join(viewer, 'index.html'), 'utf8');
	const input = html.match(/<input id="code"[^>]+>/)[0];
	assert.doesNotMatch(input, /maxlength/);
	assert.match(input, /pattern="\[0-9\]\{8\}"/);
	const nodes = new Map();
	function by(id) {
		if (!nodes.has(id)) nodes.set(id, Object.assign(element('div'), {
			addEventListener(name, fn) { this[name] = fn; }, focus() {},
			setSelectionRange(start) { this.selectionStart = start; }
		}));
		return nodes.get(id);
	}
	const document = {getElementById: by, querySelector: by, addEventListener() {}};
	const sent = [];
	const fetch = async (_, options) => {
		sent.push(JSON.parse(options.body));
		return {ok:false, json:async () => ({})};
	};
	// Leave identification offline and drive only the code form.
	require('node:vm').runInNewContext(fs.readFileSync(path.join(viewer, 'screen.js'), 'utf8'), {
		document, window: {addEventListener() {}}, navigator: {language:'en'},
		fetch, AbortController, setInterval() {}, setTimeout, clearTimeout
	});
	const code = by('code'), event = {preventDefault() {}};
	await by('request').onclick();
	assert.match(by('problem').textContent, /Check that chat is ready/);
	assert.deepEqual(sent.shift(), {action:'request'});
	code.invalid(event);
	assert.match(by('notice').textContent, /8/);
	for (const text of ['0123 4567', ' 0123\u00a04567\u3000', '01234567', '012345678', '0123a4567', '0123456']) {
		code.value = text;
		code.selectionStart = text.length;
		code.input();
		assert.equal(by('notice').textContent, '');
		assert.equal(code.selectionStart, code.value.length);
		await by('form').submit(event);
		if (!code.value) assert.match(by('notice').textContent, /Pairing failed/);
	}
	assert.deepEqual(sent, Array(3).fill({action:'pair', code:'01234567'}));
}

async function panelTest() {
	const preview = {ok: true, host: '192.168.1.1', states: {ext: 'live'}, pair: 'off',
		revision: 'first', rows: [{source: 'ext', at: 1, text: '测试正文'}]};
	bindings.location = bindings.window.location = {protocol: 'https:', hostname: preview.host, port: '8443'};
	bindings.document.addEventListener = () => {};
	let read = true, control = true, loads = 0, stopped = false;
	let comments = {session:'test',feed:'current',rows:[{text:'本场正文',at:2}]};
	const actions = [];
	const host = {state: 'streaming', enabled: true, session: 'test', ps5_redirect: true,
		ps5_chat: false, chat_sources: true, irc: 'ready', irc_clients: 0, chat: 'ready'};
	uci.callSet = uci.apply = () => assert.fail('dashboard must not change persistent relay preferences');
	bindings.rpc.declare = ({object,method}) => async (key, input) => {
		if (object === 'session') return key === 'ubus' ? control : read;
		if (object === 'uci') assert.fail('dashboard must not read sender settings');
		if (object === 'consolelive' && method === 'comments') return structuredClone(comments);
		if (object !== 'livepanel') return structuredClone(host);
		if (stopped) return {ok:false, error:'stopped'};
		if (method === 'status') return preview;
		if (key === 'preview') return structuredClone(preview);
		const data = JSON.parse(input);
		actions.push([key, data]);
		if (key === 'ps5_start' || key === 'ps5_stop') preview.ps5_forwarding = key === 'ps5_start';
		if (key === 'display_qr') return {ok: true, qr: []};
		if (key === 'pair') {
			preview.pair = 'pending';
			preview.revision = 'code';
			preview.viewer = data.peer;
			preview.remain = 120;
			return {ok: true, pin:'01234567', revision: 'code'};
		}
		return {ok:true};
	};
	const view = load('view/livepanel');
	const page = await view.render(true);
	checkWebsite(page);
	function find(node, label) {
		if (node.textContent === label) return node;
		for (const child of node.children || []) {
			if (typeof child !== 'object') continue;
			const found = find(child, label);
			if (found) return found;
		}
	}
	const group = (node, cls) => node.attrs.class?.split(' ').includes(cls) ? node
		: node.children.filter(n => typeof n === 'object').map(n => group(n, cls)).find(Boolean);
	await poller();
	const secondary = group(page, 'lp-secondary'), ps5 = group(page, 'lp-console');
	const dash = group(page, 'lp-dashboard');
	assert.ok(dash.children.indexOf(ps5) < dash.children.indexOf(secondary));
	assert.ok(!secondary.open && !group(page, 'lp-settings').open);
	assert.equal(group(page, 'lp-tools').open, undefined);
	assert.ok(!group(secondary, 'lp-settings'));
	assert.deepEqual(actions, []);
	assert.ok(!group(secondary, 'lp-preview'));
	assert.ok(dash.children.indexOf(group(page, 'lp-preview')) < dash.children.indexOf(secondary));
	assert.ok(find(page, '测试正文'));
	stopped = true;
	host.feed = 'current';
	await poller();
	const link = find(ps5, '设置 PS5 弹幕');
	assert.ok(link.href.endsWith('/main#chat'));
	assert.equal(link.name, 'a');
	assert.ok(find(page, '本场正文'));
	assert.deepEqual(actions, []);
	// A paired but idle screen must not replace current PS5 messages with its old rows.
	stopped = false;
	preview.pair = 'paired';
	preview.states.ext = 'off';
	await poller();
	assert.ok(find(page, '本场正文'));
	assert.ok(!find(page, '测试正文'));
	comments.session = 'other';
	await poller();
	assert.ok(group(page, 'lp-preview').hidden);
	stopped = true;
	preview.pair = 'off';
	preview.states.ext = 'live';
	secondary.open = false;
	delete host.feed;
	host.chat_sources = false;
	await poller();
	assert.ok(find(ps5, '选择弹幕来源').href.endsWith('/main#chat'));
	host.chat_sources = true;
	host.ps5_chat = true;
	await poller();
	assert.ok(find(ps5, '等待 PS5 聊天连接'));
	host.irc_clients = 1;
	await poller();
	assert.ok(find(ps5, 'PS5 聊天已连接'));
	host.ps5_sent = true;
	await poller();
	assert.ok(find(ps5, '已向 PS5 发送弹幕'));
	host.state = 'stalled';
	await poller();
	assert.ok(find(ps5, '画面中断'));
	host.state = 'streaming';
	host.irc = 'rules';
	await poller();
	assert.ok(find(ps5, 'PS5 弹幕暂不可用'));
	host.irc = 'ready';
	host.ps5_redirect = false;
	await poller();
	assert.ok(find(ps5, '本场弹幕'));
	assert.ok(!find(ps5, '设置 PS5 播送'));
	host.ps5_redirect = true;
	host.chat = 'permission';
	await poller();
	assert.ok(find(ps5, '弹幕来源暂不可用'));
	assert.ok(find(ps5, '哔哩哔哩应用缺少直播间消息权限。'));
	host.chat_sources = false;
	await poller();
	assert.ok(find(ps5, '选择弹幕来源').href.endsWith('/main#chat'));
	assert.ok(!secondary.open && !group(page, 'lp-settings').open);
	await find(secondary, '打开设置').click();
	assert.ok(group(page, 'lp-settings').open);
	stopped = false;
	preview.states.douyin = 'live';
	host.chat = 'off';
	host.ps5_sent = false;
	await poller();
	assert.deepEqual(actions, []);
	assert.ok(!group(page, 'lp-tools').open);
	const directRow = group(ps5, 'lp-direct');
	assert.ok(ps5.children.includes(directRow));
	await find(ps5, '本场将抖音弹幕推到 PS5').click();
	assert.deepEqual(actions.at(-1), ['ps5_start',
		{session:'test', sources:['douyin'], revision:'first', approved:true}]);
	await find(ps5, '停止推送看板弹幕').click();
	assert.deepEqual(actions.at(-1), ['ps5_stop', {}]);
	delete preview.states.douyin;
	group(page, 'lp-tools').open = false;
	host.chat_sources = true;
	assert.ok(!find(ps5, '关闭 PS5 弹幕'));
	assert.equal(host.ps5_chat, true);
	host.ps5_chat = false;
	actions.length = 0;
	preview.requests = ['192.168.1.2'];
	await poller();
	assert.ok(!secondary.open && find(secondary, '有设备申请连接'));
	delete preview.requests;
	await poller();
	assert.deepEqual(actions, []);
	secondary.open = true;
	await secondary.toggle();
	assert.equal(find(page, '直播管理').attrs.class, 'lp-tag');
	assert.equal(group(page, 'lp-tools').open, false);
	assert.equal(group(page, 'lp-pair').hidden, true); // No device has been granted access.
	assert.equal(group(page, 'lp-address').hidden, false);
	assert.equal(find(page, '试用示例弹幕').hidden, true);
	assert.deepEqual(actions, [['display_qr', {url:'https://192.168.1.1:8443/livepanel/'}]]);
	assert.ok(find(page, '测试正文'));
	preview.states.video = 'sending';
	await poller();
	assert.equal(group(page, 'lp-tools').open, true);
	assert.equal(find(page, '清空看板并停止临时转推').name, 'button');
	assert.equal(find(page, '停止转推').hidden, false);
	preview.states.video = 'off';
	preview.states.bili = 'live';
	await poller();
	assert.equal(find(page, '随本场直播结束').hidden, false);
	preview.requests = ['192.168.1.2'];
	await poller();
	const allow = find(page, '允许并生成配对码');
	assert.match(allow.attrs['aria-label'], /192\.168\.1\.2/);
	assert.equal(actions.length, 1);
	await allow.click();
	assert.deepEqual(actions.at(-1), ['pair', {peer:'192.168.1.2', revision:'first', requested:true, approved:true}]);
	assert.deepEqual(group(page, 'lp-pin').children.map(n => n.textContent), ['0123', '4567']);
	assert.equal(find(page, '取消配对码').hidden, false);
	preview.revision = 'other-tab';
	await poller();
	assert.equal(group(page, 'lp-pin').textContent, '');
	assert.equal(group(page, 'lp-pin').children.length, 0);
	assert.ok(find(page, '此页无法再次查看配对码。请取消配对码后重新生成。'));
	preview.pair = 'paired';
	preview.remain = 600;
	await poller();
	assert.equal(find(page, '断开设备').hidden, false);
	preview.pair = 'off';
	preview.rows = [];
	preview.requests = [];
	await poller();
	assert.ok(find(page, '等待下一条弹幕…'));
	assert.equal(group(page, 'lp-changed').hidden, false);
	preview.states = {ext: 'off'};
	await poller();
	assert.equal(group(page, 'lp-follow').hidden, true);
	assert.equal(find(page, '试用示例弹幕').disabled, false);
	assert.equal(find(page, '试用示例弹幕').hidden, false);
	assert.equal(group(page, 'lp-preview').hidden, true);
	preview.demo = true;
	preview.demo_seconds = 265;
	preview.rows = [{ source:'demo', sample:1, text:'sample fallback', at:1 }];
	await poller();
	assert.ok(find(page, '刚才那个转身太漂亮了！'));
	assert.equal(group(page, 'lp-tools').hidden, true);
	assert.equal(find(page, '结束演示').hidden, false);
	assert.ok(find(page, '示例弹幕（剩余 5 分钟）'));
	assert.ok(find(page, '我已核对地址，只允许这台设备查看本次演示。'));
	assert.ok(find(page, '核对设备上的地址。仅允许这台设备查看示例弹幕，演示结束后自动断开。'));
	preview.demo = false;
	preview.rows = [];
	preview.states = {douyin:'waiting'};
	await poller();
	assert.equal(group(page, 'lp-tools').hidden, false);
	assert.equal(find(page, '试用示例弹幕').hidden, true);
	assert.equal(group(page, 'lp-preview').hidden, true);
	read = false;
	uci.load = async () => { loads++; throw new Error('read access denied'); };
	const viewer = await view.render(await view.load());
	assert.equal(loads, 0);
	read = true;
	assert.equal(await view.load(), false);
	assert.equal(loads, 1);
	await poller();
	assert.equal(view.handleSave, null);
	assert.equal(find(viewer, '试用示例弹幕').disabled, true);
	assert.equal(find(viewer, '生成配对码').disabled, true);
	assert.ok(!find(viewer, '开启 PS5 弹幕'));
	control = false;
	const denied = await load('view/livepanel').render(true);
	await poller();
	assert.equal(group(denied, 'lp-tools').hidden, true);
	bindings.location.protocol = 'http:';
	const http = load('view/livepanel');
	assert.equal(await http.load(), false);
	const plain = await http.render(false);
	await poller();
	assert.equal(loads, 1);
	assert.equal(group(plain, 'lp-tools').hidden, true);
	assert.equal(find(plain, '生成配对码').disabled, true);
	assert.ok(find(plain, '需要 HTTPS'));
	assert.ok(!find(plain, '开启 PS5 弹幕'));

	// Render from source without a catalog, as on a new English LuCI install.
	bindings._ = text => text;
	bindings.document.documentElement.lang = 'en';
	for (const name of ['setup', 'studio', 'accounts']) bindings[name] = load('consolelive/' + name);
	bindings.location.protocol = 'https:';
	control = true;
	preview.states = {ext:'live'};
	preview.rows = [{ source:'ext', sample:1, text:'用户正文', at:1 }];
	const english = await load('view/livepanel').render(true);
	checkWebsite(english, false);
	await poller();
	assert.ok(find(english, 'Live Dashboard'));
	assert.ok(find(english, 'Connect a phone or TV'));
	assert.ok(find(english, '用户正文'));
	preview.demo = true;
	preview.rows = [{ source:'demo', sample:1, text:'sample fallback', at:1 }];
	await poller();
	assert.ok(find(english, 'What a turn!'));
	assert.ok(find(english, 'Sample chat (5 min left)'));
}
test().catch(error => { console.error(error); process.exitCode = 1; });
