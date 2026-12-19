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
	connecting: '正在连接 B 站', ready: 'B 站弹幕已连接', config: '请检查 B 站账号配置',
	reconnect: '连接异常，等待重试', offline: '房间未开播', ended: '已下播',
	connection_ended: '弹幕长连已结束', restricted: '房间受限，已停止读取',
	login: '请在账号管理中授权 B 站账号', wrong_room: '直播间与授权账号不符，已停止读取',
	permission: '请核对长连权限，确认后重新启用弹幕', missing: '缺少弹幕组件'
};

function timeOf(seconds) {
	return new Date(seconds * 1000).toLocaleTimeString();
}

function dashboard() {
	const video = E('span', { class: 'cl-status' }, '正在读取状态…');
	const source = E('span', { class: 'cl-status' });
	const diagnostics = studio.diagnostics();
	const header = E('div', { class: 'cl-header' }, [
		E('h2', { name: 'content' }, [setup.emblem(), setup.wordmark()]),
		E('div', { class: 'cl-statuses' }, [video, source]),
		diagnostics.toggle
	]);
	const output = E('p');
	const ingest = E('input', { type: 'text', readonly: 'readonly', 'aria-label': '发送端的服务器地址' });
	const inputHelp = E('p');
	const copyIngest = E('button', { type: 'button', class: 'btn cbi-button-action', click: async ev => {
			const button = ev.currentTarget;
			try { await navigator.clipboard.writeText(ingest.value); button.textContent = '已复制'; }
			catch (err) { ingest.focus(); ingest.select(); button.textContent = '已选中，请手动复制'; }
		} }, '复制接收地址');
	const inputPanel = E('div', { class: 'cl-link', hidden: 'hidden' }, [
		inputHelp, ingest, copyIngest
	]);
	const hint = E('p');
	const address = E('input', { type: 'text', readonly: 'readonly',
		'aria-label': '本场 HTTP-FLV 播放链接' });
	const viewers = E('p');
	const copy = E('button', { type: 'button', class: 'btn cbi-button-action',
		click: async () => {
			const value = address.value;
			if (!value) return;
			try {
				await navigator.clipboard.writeText(value);
				if (address.value === value) copy.textContent = '已复制';
			} catch (err) {
				address.focus();
				address.select();
				copy.textContent = '已选中，请手动复制';
			}
		}
	}, '复制播放链接');
	const panel = E('div', { class: 'cl-link', hidden: 'hidden' }, [viewers, address, copy]);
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
		if (address.value !== (r.address || '')) {
			address.value = r.address || '';
			copy.textContent = '复制播放链接';
		}
		panel.hidden = !r.address;
		const scope = r.http_scope === 'subnet' ? '整个所选局域网' : '仅指定设备';
		viewers.textContent = 'HTTP-FLV  %s  %d/%d 个播放连接  '.format(scope, r.clients || 0, r.http_limit || 4) +
			(r.reuse_link ? '地址沿用到转推服务重启' : '停播后地址失效');
		if (r.address && r.reuse_link && (r.state === 'waiting' || r.state === 'retry'))
			viewers.textContent = '链接已预留，收到视频后可播放。' + viewers.textContent;
		const ps5Mode = !!r.ps5_redirect;
		inputPanel.hidden = !r.ingest || (ps5Mode && r.state === 'streaming');
		ingest.hidden = ps5Mode;
		copyIngest.hidden = ps5Mode;
		if (ps5Mode) {
			inputHelp.textContent = '已开启 PS5 原生播送接收：在 PS5 上点「播送」并选择 Twitch，画面和声音会转到本机（Twitch 不会收到本场音视频）。';
		} else {
			inputHelp.textContent = '在推流软件中选择自定义 RTMP，服务器填下方地址，串流密钥填 consolelive（请勿填平台密钥）。';
			if (r.state === 'waiting' || r.state === 'retry')
				inputHelp.textContent += ' 当前未开启 PS5 重定向，请勿在 PS5 上选择 Twitch 开播。';
		}
		if (ingest.value !== (r.ingest || '')) {
			ingest.value = r.ingest || '';
			copyIngest.textContent = '复制接收地址';
		}
		const details = [sourceStates[r.chat]];
		if (r.chat === 'ready')
			details.push('收到 %d 条，已过滤 %d 条'.format(r.count + r.filtered, r.filtered));
		if (r.ps5_chat && r.enabled) {
			if (r.irc === 'ready') details.push(r.irc_clients > 0 ? 'PS5 弹幕已连接' : '等待 PS5 连接弹幕');
			else if (r.irc === 'error') details.push('PS5 弹幕端口启动失败');
			else details.push('PS5 弹幕桥未运行');
		}
		source.textContent = details.filter(Boolean).join('  ');
		source.hidden = !source.textContent;
		output.textContent = r.chat === 'ready'
			? (r.ps5_chat ? '本页与 PS5 播送弹幕同步显示，不含昵称' : '仅在本页显示，不含昵称') : '';
		output.hidden = !output.textContent;
		const missing = [];
		if (r.http_installed === false) missing.push('缺少视频服务组件');
		if (r.installed === false) missing.push('缺少弹幕组件');
		hint.textContent = missing.join('  ');
		hint.hidden = !hint.textContent;
	}
	return { node: E('div', { class: 'cl-dashboard' },
		[header, diagnostics.panel, inputPanel, panel, output, hint, chatPanel]),
		update, showComments, clearComments };
}

return view.extend({
	addFooter() {
		// Keep LuCI's action handlers, confirmation modes and permission checks.
		const footer = this.super('addFooter', []);
		const actions = footer.querySelector('.cbi-page-actions');
		if (actions) {
			actions.classList.add('cl-actions');
			for (const [selector, label] of Object.entries({
				'.cbi-button-apply li[data-value="0"]': '保存并应用',
				'.cbi-button-apply li[data-value="1"]': '应用（不自动回滚）',
				'.cbi-button-save': '保存',
				'.cbi-button-reset': '重置'
			})) {
				const item = actions.querySelector(selector);
				if (item) item.textContent = label;
			}
			const apply = actions.querySelector('.cbi-button-apply');
			if (apply) {
				apply.setAttribute('role', 'button');
				apply.addEventListener('keydown', ev => {
					if (ev.target !== apply || ev.defaultPrevented || ev.repeat || apply.hasAttribute('open') ||
						apply.hasAttribute('disabled') || !['Enter', ' '].includes(ev.key)) return;
					ev.preventDefault();
					apply.click();
				});
			}
		}
		return footer;
	},

	load() {
		return Promise.all([getStatus().catch(() => ({})), getHostHints().catch(() => ({})),
			uci.load('consolelive').then(() => !!uci.get('consolelive', 'main')).catch(() => false)]);
	},

	render([initial, hints, settings]) {
		const display = dashboard();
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
			return assemble(E('p', {}, '仅查看直播状态。没有配置权限或配置暂时无法读取。'), false);
		}

		const m = new form.Map('consolelive');
		const s = m.section(form.NamedSection, 'main', 'relay');
		s.tab('media', '视频转推');
		s.tab('chat', '弹幕显示');
		s.tab('accounts', '账号管理');
		const media = (...args) => s.taboption('media', ...args);
		const chat = (...args) => s.taboption('chat', ...args);

		const enabled = media(form.Flag, 'enabled', '启用转推',
			'保存并应用后生效。只在可信局域网内使用明文 RTMP。');
		enabled.rmempty = false;
		const approved = media(form.Flag, 'approved', '确认拥有内容传播权及目标平台授权',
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
		let o = media(form.ListValue, 'ps5_redirect', '视频来源',
			'PS5 无需改设置，在主机上点「播送 → Twitch」即自动转到本机；使用其他推流软件时选择自定义 RTMP。');
		o.value('1', 'PS5 原生播送（推荐）');
		o.value('0', '自定义 RTMP 推流（不重定向 1935）');
		o.default = '1';
		o.rmempty = false;
		o.cfgvalue = function(id) {
			const configured = uci.get('consolelive', id, 'publisher') || uci.get('consolelive', id, 'enabled') === '1';
			const saved = uci.get('consolelive', id, 'ps5_redirect');
			return configured ? (saved === '1' ? '1' : '0') : '1';
		};
		o = media(widgets.NetworkSelect, 'interface', '设备所在网络');
		o.nocreate = true;
		o.rmempty = false;
		const publisher = media(form.Value, 'publisher', 'PS5 / 发送端 IPv4 地址',
			'填写 PS5 的固定局域网 IP（自定义推流模式下填推流设备 IP）。只允许此设备向路由器发送画面。');
		suggestHosts(publisher, hints);
		publisher.placeholder = '选择 PS5 或手动输入';
		publisher.datatype = 'ip4addr("nomask")';
		const privateIP = (_, v) => !v || /^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)/.test(v) || '请填写私有 IPv4 地址';
		publisher.validate = privateIP;
		requiredForRelay(publisher);
		o = media(form.ListValue, 'mode');
		setup.choices(o, '你想怎么播？', setup.video);
		requiredForRelay(o, '启用转推前，请选择输出方式。');
		o.validate = (id, v) => !['studio', 'http'].includes(v) ||
			(v === 'studio' ? status.studio_installed : status.http_installed) !== false ||
			enabled.formvalue(id) !== '1' || '请检查视频服务组件后再启用';
		o = media(form.Value, 'grace', '等待发送端重连的秒数',
			'仅适用于插件创建的直播。超时、暂停或停用插件时请求关播，填 0 不等待。');
		o.depends('mode', 'studio');
		o.default = '15';
		o.datatype = 'range(0,90)';
		o.retain = true;
		o = media(form.Flag, 'preview', '同时提供局域网播放链接',
			'在推送到平台的同时，允许局域网设备通过 HTTP-FLV 观看。');
		o.depends('mode', 'studio');
		o.default = '0';
		o.retain = true;
		o = media(form.ListValue, 'http_scope', '观看范围',
			'选择整个局域网后，发送端所在子网里拿到链接的设备都能观看。链接和音视频均为明文，请勿对外分享。');
		o.depends('mode', 'http');
		o.depends({mode: 'studio', preview: '1'});
		o.value('device', '仅指定设备');
		o.value('subnet', '整个所选局域网');
		o.default = 'device';
		o.rmempty = false;
		o = media(form.Value, 'pc', '接收设备的 IPv4 地址',
			'选择允许接收画面的设备。请在可信局域网内使用。');
		o.depends('mode', 'lan');
		o.depends({mode: 'http', http_scope: 'device'});
		o.depends({mode: 'studio', preview: '1', http_scope: 'device'});
		suggestHosts(o, hints);
		o.placeholder = '选择设备或手动输入';
		o.retain = true;
		o.datatype = 'ip4addr("nomask")';
		o.validate = privateIP;
		requiredForRelay(o);
		o = media(form.Value, 'http_limit', '同时观看的连接数上限',
			'可填 1 到 32。每个播放连接都会占用一份视频带宽。');
		o.depends({mode: 'http', http_scope: 'subnet'});
		o.depends({mode: 'studio', preview: '1', http_scope: 'subnet'});
		o.default = '8';
		o.datatype = 'and(uinteger,range(1,32))';
		o.validate = (_, value) => /^(?:[1-9]|[12][0-9]|3[0-2])$/.test(value) || '请填写 1 到 32 之间的整数';
		o.rmempty = false;
		o.retain = true;
		o = media(form.Flag, 'reuse_link', '下次直播沿用这个链接',
			'开启后可提前复制链接，直到转推服务重启。默认每场直播换一个链接。');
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

		const chatEnabled = chat(form.Flag, 'bili_chat', '启用 B 站官方弹幕',
			'仅在视频传输期间连接已授权的直播间，最新 30 条仅在本页显示。需应用获批直播间消息长连权限。');
		chatEnabled.rmempty = false;
		const biliProfile = chat(form.ListValue, 'bili_profile', '已授权的 B 站账号',
			'先在账号管理中添加账号，保存并应用后扫码授权。');
		function populateBiliProfiles(select) {
			if (Array.isArray(biliProfile.keylist)) biliProfile.keylist = [];
			if (Array.isArray(biliProfile.vallist)) biliProfile.vallist = [];
			const choices = [['', '请选择账号']];
			for (const target of uci.sections('consolelive', 'target'))
				if (target.kind === 'bili') choices.push([target['.name'], target.label || target['.name']]);
			for (const [val, label] of choices) biliProfile.value(val, label);
			if (!select) return;
			const current = select.value;
			select.replaceChildren(...choices.map(([val, label]) => E('option', { value: val }, label)));
			select.value = choices.some(([val]) => val === current) ? current : '';
		}
		populateBiliProfiles();
		o = biliProfile;
		o.depends('bili_chat', '1');
		o.retain = true;
		o.rmempty = false;
		o.validate = (id, v) => chatEnabled.formvalue(id) !== '1' ||
			(/^[a-zA-Z0-9_]{1,48}$/.test(v) && uci.get('consolelive', v, 'kind') === 'bili') ||
			'请先在账号管理添加 B 站账号并选择该账号';
		const extChat = chat(form.Flag, 'ext_chat', '启用外部弹幕接入',
			'在本机回环 127.0.0.1:18086/v1/comments 接收已授权的本地外部弹幕源，经屏蔽词过滤后同步显示在管理页、PS5 播送浮层与直播看板。');
		extChat.rmempty = false;
		const extChatKey = chat(form.Value, 'ext_chat_key', '外部弹幕接入密钥',
			'至少 32 个 URL 安全字符（Authorization: Bearer）。仅限本机回环访问。');
		extChatKey.depends('ext_chat', '1');
		extChatKey.password = true;
		extChatKey.retain = true;
		extChatKey.validate = (id, v) => extChat.formvalue(id) !== '1' ||
			/^[A-Za-z0-9._~-]{32,256}$/.test(v || '') || '请填写 32 至 256 个字母、数字或 . _ ~ - 字符';
		const ps5Chat = chat(form.Flag, 'ps5_chat', '同时显示在 PS5 播送弹幕',
			'PS5 原生播送时，把这里收到的弹幕送到主机的播送弹幕界面。仅在局域网内转发，不会写入 Twitch 聊天室。');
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
