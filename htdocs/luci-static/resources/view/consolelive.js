'use strict';
'require view';
'require form';
'require tools.widgets as widgets';
'require rpc';
'require poll';
'require uci';
'require consolelive.studio as studio';
'require consolelive.setup as setup';
'require consolelive.accounts as accounts';

const getStatus = rpc.declare({
	object: 'consolelive', method: 'status', expect: { '': {} }
});
const getComments = rpc.declare({
	object: 'consolelive', method: 'comments', expect: { '': {} }
});
const getHostHints = rpc.declare({
	object: 'luci-rpc', method: 'getHostHints', expect: { '': {} }
});
const canAccess = rpc.declare({
	object: 'session', method: 'access', params: ['scope', 'object', 'function'], expect: { access: false }
});

function suggestHosts(field, hints) {
	const choices = new Map();
	for (const [mac, host] of Object.entries(hints || {})) {
		const name = String(host.name || '').replace(/[^a-zA-Z0-9_.\-\u4e00-\u9fff]/g, '').slice(0, 48);
		const label = [name, /^[0-9a-f:]{17}$/i.test(mac) ? mac : ''].filter(Boolean).join(' ');
		for (const ip of L.toArray(host.ipaddrs || host.ipv4)) {
			if (/^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$/.test(ip))
				choices.set(ip, label);
		}
	}
	for (const [ip, label] of choices)
		field.value(ip, label ? ip + ' (' + label + ')' : ip);
}

const mediaStates = {
	stopped: '服务未运行', waiting: '等待本机收到 RTMP 视频', streaming: '已收到视频',
	stalled: '超过 20 秒没有视频进度', retry: '上次连接异常，等待重新开播'
};
const sourceStates = {
	off: '弹幕已关闭', unavailable: '弹幕服务未运行', waiting: '等待视频',
	connecting: '正在连接 B 站', ready: '弹幕已连接', config: '请检查哔哩哔哩应用配置',
	reconnect: '连接异常，等待重试', offline: '房间未开播', ended: '已下播',
	connection_ended: '弹幕长连已结束', restricted: '房间受限，已停止读取',
	login: '请到「平台接入」授权哔哩哔哩主播账号', wrong_room: '直播间与授权账号不符，已停止读取',
	permission: '请核对长连权限，确认后重新启用弹幕', missing: '缺少弹幕组件'
};

function timeOf(seconds) {
	return new Date(seconds * 1000).toLocaleTimeString();
}

function streamLink(label, action) {
	const field = E('input', { type: 'text', readonly: 'readonly', dir: 'ltr',
		'aria-label': label, autocomplete: 'off', spellcheck: 'false' });
	const copy = E('button', { type: 'button', class: 'btn', 'aria-live': 'polite',
		click: async () => {
			const value = field.value;
			if (!value) return;
			try {
				await navigator.clipboard.writeText(value);
				if (field.value === value) copy.textContent = '已复制';
			} catch (err) {
				if (field.value !== value) return;
				field.focus();
				field.select();
				copy.textContent = '已选中，请手动复制';
			}
		}
	}, action);
	const row = E('div', { class: 'cl-link-row' }, [field, copy]);
	const note = E('p');
	const node = E('div', { class: 'cl-link' }, [row, note]);
	function update(value, message) {
		if (field.value !== (value || '')) {
			field.value = value || '';
			copy.textContent = action;
		}
		row.hidden = !value;
		if (note.textContent !== message) note.textContent = message;
	}
	return { node, update };
}

function dashboard(statusOnly) {
	const video = E('span', { class: 'cl-status' }, '正在读取状态…');
	const source = E('span', { class: 'cl-status' });
	const diagnostics = studio.diagnostics();
	const header = E('div', { class: 'cl-header' }, [
		E('h2', { name: 'content' }, [setup.emblem(), setup.wordmark()]),
		E('div', { class: 'cl-statuses' }, [video, source]),
		diagnostics.toggle
	]);
	const hint = E('p');
	const ps5Hint = E('p', { class: 'cl-local-note' });
	const ingest = streamLink('发送端的服务器地址', '复制接收地址');
	const playback = streamLink('本场 HTTP-FLV 播放链接', '复制链接');
	const readonlyLink = statusOnly && E('div', { class: 'cl-fields' },
		[E('h3', {}, setup.video.http.heading), playback.node]);
	const comments = E('div', { class: 'cl-chat-list' });
	let expanded = false;
	let lastFeed = '';
	function expand(on) {
		expanded = on;
		chatPanel.classList.toggle('cl-chat-expanded', on);
		toggle.textContent = on ? '返回设置' : '大字查看';
	}
	const toggle = E('button', { type: 'button', class: 'btn', click: () => expand(!expanded) }, '大字查看');
	const chatPanel = E('div', { class: 'cl-chat-panel', hidden: 'hidden' }, [
		E('div', { class: 'cl-chat-head' }, [E('strong', {}, '本场弹幕（最新 30 条）'), toggle]), comments
	]);
	function clearComments() {
		if (expanded) expand(false);
		chatPanel.hidden = true;
		comments.textContent = '';
		lastFeed = '';
	}
	async function showComments(r) {
		if (!r.session || r.state !== 'streaming' || r.chat !== 'ready') return clearComments();
		const key = [r.session, r.feed, r.count].join('/');
		if (lastFeed === key) return;
		const response = await getComments();
		if (response.session !== r.session || response.feed !== r.feed || !Array.isArray(response.rows))
			return clearComments();
		const fragment = document.createDocumentFragment();
		for (const row of response.rows.slice().reverse()) {
			const line = E('div', { class: 'cl-chat-row' });
			line.textContent = timeOf(row.at) + '  ' + row.text;
			fragment.appendChild(line);
		}
		comments.replaceChildren(fragment);
		if (!response.rows.length) comments.textContent = '等待新弹幕…';
		chatPanel.hidden = false;
		lastFeed = key;
	}
	function update(r) {
		video.textContent = mediaStates[r.state] || '读取状态失败';
		video.dataset.state = r.state || 'error';
		source.dataset.state = r.chat || 'off';
		if (r.state === 'stopped' && r.enabled === false)
			video.textContent = '转推已关闭';
		else if (r.state === 'waiting' && r.ps5_redirect)
			video.textContent = '等待 PS5 播送';
		if (r.state === 'streaming') {
			const parts = [video.textContent];
			if (r.duration > 0) parts.push('%d 秒'.format(r.duration));
			if (r.fps > 0) parts.push('%d fps'.format(r.fps));
			if (r.bitrate > 0) parts.push('%d kb/s'.format(r.bitrate));
			video.textContent = parts.join('  ');
		}
		const scope = r.http_scope === 'subnet' ? '整个所选局域网可看' : '仅指定设备可看';
		const reserved = r.reuse_link && (r.state === 'waiting' || r.state === 'retry');
		const audience = '%s，已连接 %d/%d。'.format(scope, r.clients || 0, r.http_limit || 4);
		const expires = r.reuse_link ? '服务重启后失效' : '停播后失效';
		const next = r.enabled === false ? '启用转推并保存设置，开播后即可复制链接。'
			: r.state === 'stopped' || !r.state ? '暂时无法获取链接，请检查转推状态。'
			: '收到画面后，这里会显示播放链接。';
		playback.update(r.address, r.address
			? (reserved ? '开播后' : '') + '用 VLC 等播放器打开，链接' + expires + '。\n当前' + audience : next);
		ps5Hint.textContent = r.ps5_redirect && r.ingest && r.state === 'waiting'
			? '在 PS5 上选择「播送 → Twitch」即可开始。'
			: '保存并应用后，请等到显示「等待 PS5 播送」再从主机开播。';
		ps5Hint.hidden = !!r.ps5_redirect && r.state === 'streaming';
		const server = !r.ps5_redirect && r.ingest;
		ingest.update(server, server
			? '串流密钥填 consolelive。请勿填写平台密钥。此模式下请勿在 PS5 上选择 Twitch 开播。'
			: '保存并应用后，这里会显示推流软件需要的服务器地址。');
		if (statusOnly) {
			readonlyLink.hidden = !r.address;
			ingest.node.hidden = !server;
		}
		const details = [r.chat === 'waiting' && r.state === 'streaming'
			? '等待弹幕来源连接' : sourceStates[r.chat]];
		if (r.chat === 'ready')
			details.push('收到 %d 条，已过滤 %d 条'.format((r.count || 0) + (r.filtered || 0), r.filtered || 0));
		if (r.ps5_chat && r.enabled) {
			if (r.irc === 'ready') details.push(r.irc_clients > 0 ? 'PS5 弹幕已连接' : '等待 PS5 连接弹幕');
			else if (r.irc === 'error') details.push('PS5 弹幕端口启动失败');
			else details.push('PS5 弹幕桥未运行');
		}
		source.textContent = details.filter(Boolean).join('  ');
		source.hidden = !source.textContent;
		const missing = [];
		if (r.http_installed === false) missing.push('缺少视频服务组件');
		if (r.installed === false) missing.push('缺少弹幕组件');
		hint.textContent = missing.join('  ');
		hint.hidden = !hint.textContent;
	}
	return { node: E('div', { class: 'cl-dashboard' },
		[header, diagnostics.panel, hint, chatPanel]),
		ingest: ingest.node, playback: playback.node, readonlyLink, ps5Hint,
		update, showComments, clearComments };
}

return view.extend({
	addFooter() {
		return setup.formActions(this.super('addFooter', []));
	},

	async load() {
		const state = getStatus().catch(() => ({}));
		const read = await canAccess('uci', 'consolelive', 'read').catch(() => false);
		if (read !== true) return [await state, {}, false];
		return Promise.all([state, getHostHints().catch(() => ({})),
			uci.load('consolelive').then(() => !!uci.get('consolelive', 'main')).catch(() => false)]);
	},

	render([initial, hints, settings]) {
		const display = dashboard(!settings);
		let status = initial, accountPanel;
		display.update(status);

		function assemble(node, writable) {
			const manager = studio.livePanel(writable);
			async function update() {
				status = await getStatus().catch(() => ({}));
				display.update(status);
				await Promise.all([manager.refresh(), accountPanel?.refresh(),
					display.showComments(status).catch(display.clearComments)]);
			}
			poll.add(update, 2);
			manager.refresh();
			return E('div', { class: 'cl-page' }, [
				E('link', { rel: 'stylesheet', href: L.resource('consolelive/consolelive.css') }),
				display.node, manager.root, node
			]);
		}
		if (!settings) {
			this.handleSave = this.handleSaveApply = this.handleReset = null;
			return assemble(E('div', { class: 'cl-readonly' }, [display.ingest, display.readonlyLink,
				E('p', {}, '仅查看直播状态。没有配置权限或配置暂时无法读取。')]), false);
		}

		const m = new form.Map('consolelive');
		const s = m.section(form.NamedSection, 'main', 'relay');
		s.tab('media', '视频转推');
		s.tab('chat', '弹幕显示');
		s.tab('accounts', '平台接入');
		const media = (...args) => s.taboption('media', ...args);
		const chat = (...args) => s.taboption('chat', ...args);

		const enabled = media(form.Flag, 'enabled', '启用转推',
			'点「保存并应用」后生效。只在可信的局域网内使用。');
		enabled.rmempty = false;
		const approved = media(form.Flag, 'approved', '我有权传播这些内容，向平台推流时也已获得平台授权',
			'变更来源或平台时请重新核对权限。');
		approved.depends('enabled', '1');
		approved.retain = true;
		approved.rmempty = false;
		// LuCI passes the checkbox's HTML value even when it is unchecked.
		approved.validate = id => enabled.formvalue(id) !== '1' || approved.formvalue(id) === '1' || '请先勾选授权确认';
		const parseApproved = approved.parse;
		approved.parse = function(id) {
			if (enabled.formvalue(id) === '1' && this.formvalue(id) !== '1')
				return Promise.reject(new TypeError('启用转推前，请先勾选下方授权确认。'));
			return parseApproved.call(this, id);
		};
		// Allow saving a partial configuration while the relay is off. Perform
		// the final presence check at save time using the current checkbox.
		function requiredForRelay(field, message) {
			field.rmempty = true;
			const parse = field.parse;
			field.parse = function(id) {
				if (this.isActive(id) && enabled.formvalue(id) === '1' && !this.formvalue(id))
					return Promise.reject(new TypeError(message || '启用转推前，请填写' + this.title + '。'));
				return parse.call(this, id);
			};
		}
		let o = media(form.ListValue, 'ps5_redirect', '画面来源');
		o.value('1', 'PS5 原生播送');
		o.value('0', 'OBS 等推流软件（RTMP）');
		o.default = '1';
		o.rmempty = false;
		o.cfgvalue = function(id) {
			const configured = uci.get('consolelive', id, 'publisher') || uci.get('consolelive', id, 'enabled') === '1';
			const saved = uci.get('consolelive', id, 'ps5_redirect');
			return configured ? (saved === '1' ? '1' : '0') : '1';
		};
		o = media(form.DummyValue, '_ps5_hint');
		o.depends('ps5_redirect', '1');
		o.renderWidget = () => display.ps5Hint;
		o = media(form.DummyValue, '_ingest');
		o.depends('ps5_redirect', '0');
		o.renderWidget = () => display.ingest;
		o = media(widgets.NetworkSelect, 'interface', '设备所在网络');
		o.default = 'lan';
		o.nocreate = true;
		o.rmempty = false;
		const publisher = media(form.Value, 'publisher', '发送设备的局域网 IP',
			'请使用设备的固定 IP，路由器只接收这台设备的画面。');
		suggestHosts(publisher, hints);
		publisher.placeholder = '选择设备或填写局域网 IP';
		publisher.datatype = 'ip4addr("nomask")';
		const privateIP = (_, v) => !v || /^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)/.test(v) || '请填写私有 IPv4 地址';
		publisher.validate = privateIP;
		requiredForRelay(publisher);
		const mode = media(form.ListValue, 'mode');
		// Offer local playback on a new, inactive installation. Missing output
		// settings on a configured relay still require an explicit choice.
		if (!uci.get('consolelive', 'main', 'publisher') && uci.get('consolelive', 'main', 'enabled') !== '1' &&
			!uci.get('consolelive', 'main', 'mode')) mode.default = 'http';
		const direct = media(form.Flag, '_direct', '直接发送到指定电脑（UDP）',
			'开启后只发给这台电脑，不生成播放链接。');
		direct.depends('mode', 'http');
		direct.depends('mode', 'lan');
		direct.load = id => uci.get('consolelive', id, 'mode') === 'lan' ? '1' : '0';
		// The switch is part of the mode selector. Only mode writes to UCI.
		direct.parse = () => Promise.resolve();
		const readMode = mode.formvalue.bind(mode);
		const output = (id, v) => v === 'http' && direct.formvalue(id) === '1' ? 'lan' : v;
		mode.formvalue = id => output(id, readMode(id));
		const renderMode = mode.renderWidget.bind(mode);
		mode.renderWidget = (id, index, value) => renderMode(id, index, value === 'lan' ? 'http' : value);
		setup.choices(mode, '把画面发到哪里？', setup.video);
		requiredForRelay(mode, '启用转推前，请选择输出方式。');
		mode.validate = (id, v) => !['studio', 'http'].includes(output(id, v)) ||
			(v === 'studio' ? status.studio_installed : status.http_installed) !== false ||
			enabled.formvalue(id) !== '1' || '请检查视频服务组件后再启用';
		o = media(form.Value, 'grace', '等待发送端重连的秒数',
			'仅适用于插件创建的直播。超时、暂停或停用插件时请求关播，填 0 不等待。');
		o.depends('mode', 'studio');
		o.default = '15';
		o.datatype = 'range(0,90)';
		o.retain = true;
		o = media(form.Flag, 'preview', '同时提供局域网播放链接');
		o.depends('mode', 'studio');
		o.default = '0';
		o.retain = true;
		o = media(form.DummyValue, '_playback');
		o.depends('mode', 'http');
		o.depends({mode: 'studio', preview: '1'});
		o.renderWidget = () => display.playback;
		o = media(form.ListValue, 'http_scope', '谁可以观看',
			'选择整个局域网后，同一子网内拿到链接的设备都能观看。请勿对外分享。');
		o.depends('mode', 'http');
		o.depends({mode: 'studio', preview: '1'});
		o.value('device', '仅指定设备');
		o.value('subnet', '整个所选局域网');
		o.default = 'device';
		o.rmempty = false;
		o.retain = true;
		o = media(form.Value, 'pc', '观看设备的局域网 IP');
		o.depends('mode', 'lan');
		o.depends({mode: 'http', http_scope: 'device'});
		o.depends({mode: 'studio', preview: '1', http_scope: 'device'});
		suggestHosts(o, hints);
		o.placeholder = '选择设备或手动输入';
		o.retain = true;
		o.datatype = 'ip4addr("nomask")';
		o.validate = privateIP;
		requiredForRelay(o);
		o = media(form.Value, 'http_limit', '最多同时观看的连接数',
			'可填 1 到 32。每个播放连接都会占用一份视频带宽。');
		o.depends({mode: 'http', http_scope: 'subnet'});
		o.depends({mode: 'studio', preview: '1', http_scope: 'subnet'});
		o.default = '8';
		o.datatype = 'and(uinteger,range(1,32))';
		o.validate = (_, value) => /^(?:[1-9]|[12][0-9]|3[0-2])$/.test(value) || '请填写 1 到 32 之间的整数';
		o.rmempty = false;
		o.retain = true;
		o = media(form.Flag, 'reuse_link', '下次直播沿用这个链接',
			'开启后可提前复制，直到转推服务重启。');
		o.depends('mode', 'http');
		o.depends({mode: 'studio', preview: '1'});
		o.default = '0';
		o.retain = true;
		o = media(form.Value, 'url', '平台推流地址', '优先用平台签发的 RTMPS 地址。固定地址和密钥会以明文保存在本机配置中。');
		o.depends('mode', 'rtmp');
		o.retain = true;
		o.placeholder = 'rtmp://example.com/live';
		o.password = true;
		o.validate = (_, v) => !v || /^rtmps?:\/\/[^/\s]+(?:\/\S*)?$/.test(v) || '请输入 RTMP 或 RTMPS 地址';
		requiredForRelay(o);
		o = media(form.Value, 'key', '推流码（密钥）', '如果上面填的是包含推流码的完整地址，这里留空。');
		o.depends('mode', 'rtmp');
		o.placeholder = '平台单独提供的推流码';
		o.retain = true;
		o.password = true;

		const chatEnabled = chat(form.Flag, 'bili_chat', '哔哩哔哩官方弹幕',
			'需要已获直播间消息权限的开放平台应用。');
		chatEnabled.rmempty = false;
		const biliProfile = chat(form.ListValue, 'bili_profile', '开放平台应用');
		function populateBiliProfiles(select) {
			if (Array.isArray(biliProfile.keylist)) biliProfile.keylist = [];
			if (Array.isArray(biliProfile.vallist)) biliProfile.vallist = [];
			const choices = [['', '请选择已授权的应用']];
			for (const target of uci.sections('consolelive', 'target'))
				if (target.kind === 'bili') choices.push([target['.name'], target.label || target['.name']]);
			if (choices.length === 1) choices[0][1] = '尚未配置应用';
			for (const [val, label] of choices) biliProfile.value(val, label);
			if (!select) return;
			const current = select.value;
			select.replaceChildren(...choices.map(([val, label]) => E('option', { value: val }, label)));
			select.value = choices.some(([val]) => val === current) ? current : '';
			select.disabled = !!m.readonly || choices.length === 1;
		}
		populateBiliProfiles();
		o = biliProfile;
		o.depends('bili_chat', '1');
		o.retain = true;
		o.rmempty = false;
		o.validate = (id, v) => chatEnabled.formvalue(id) !== '1' ||
			(/^[a-zA-Z0-9_]{1,48}$/.test(v) && uci.get('consolelive', v, 'kind') === 'bili') ||
			'请先到「平台接入」配置哔哩哔哩应用，授权主播账号后选择应用。';
		const extChat = chat(form.Flag, 'ext_chat', '外部弹幕',
			'接收路由器上已授权的本地服务发送的弹幕。');
		extChat.rmempty = false;
		const extChatKey = chat(form.Value, 'ext_chat_key', '接入密钥',
			'与本机弹幕服务使用同一密钥，至少 32 个字符。');
		extChatKey.depends('ext_chat', '1');
		extChatKey.password = true;
		extChatKey.rmempty = false;
		extChatKey.retain = true;
		extChatKey.validate = (id, v) => extChat.formvalue(id) !== '1' ||
			/^[A-Za-z0-9._~-]{32,256}$/.test(v || '') || '请填写 32 至 256 个字母、数字或 . _ ~ - 字符';
		const ps5Chat = chat(form.Flag, 'ps5_chat', '同时在 PS5 上显示',
			'只在本地显示，不写入 Twitch 聊天室。');
		ps5Chat.depends({ ps5_redirect: '1', bili_chat: '1' });
		ps5Chat.depends({ ps5_redirect: '1', ext_chat: '1' });
		ps5Chat.default = '0';
		ps5Chat.rmempty = false;
		o = chat(form.Value, 'blocked', '屏蔽词', '使用逗号分隔。正文含任一关键词时整条丢弃。');
		o.depends('bili_chat', '1');
		o.depends('ext_chat', '1');
		o.datatype = 'maxlength(512)';
		o.retain = true;
		const fields = accounts.settings(this, s);
		accountPanel = accounts.manager(s, fields, () => {
			populateBiliProfiles(m.root?.querySelector?.('[data-name="bili_profile"] select'));
		});
		setup.layout(s, accountPanel, accounts.select);
		return m.render().then(node => {
			accounts.init(node);
			return assemble(node, !m.readonly);
		});
	}
});
