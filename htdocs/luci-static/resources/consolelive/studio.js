'use strict';
'require baseclass';
'require form';
'require rpc';
'require ui';
'require uci';
'require consolelive.setup as setup';

const readStudio = rpc.declare({
	object: 'consolelive', method: 'studio', expect: { '': {} }
});
const readDiagnostics = rpc.declare({
	object: 'consolelive', method: 'diagnose', expect: { '': {} }
});
const command = rpc.declare({
	object: 'consolelive', method: 'control',
	params: ['action', 'profile', 'revision', 'value'], expect: { '': {} }
});
const kinds = {
	rtmp: '固定推流地址', temporary: '单场临时地址',
	bili: '哔哩哔哩应用（需开播权限）', douyin: '抖音设备（需自备获批应用）', external: '外部开播服务'
};
const states = {
	input_started: '发送端开始推流', input_lost: '发送端视频中断或已停播', input_error: '输入异常',
	waiting: '等待发送端视频', paused: '已暂停', checking: '正在核对直播间',
	oauth: '等待哔哩哔哩主播授权', authorizing: '正在换取账号授权', grant: '等待确认本场开播',
	douyin: '等待获批的抖音应用确认', external: '等待外部开播服务返回推流地址', starting: '正在向平台申请推流地址',
	connecting: '等待关键帧和平台连接', sending: '转推中', retry: '正在重连',
	closing: '正在请求关播', grace: '暂留本场，等待发送端重连', no_address: '等待单场地址',
	error: '需要处理'
};
const platform = {
	live: '平台返回直播中', offline: '平台返回未开播', started: '已取得本场地址',
	ended: '平台场次已结束', manual: '已手动确认关播',
	device_offline: '授权设备长时间未联系，请保持 App 在线以便关播'
};
const errors = {
	unavailable: '请启用多平台模式，并等待服务就绪。',
	action: '当前目标不支持这项操作。', busy: '正在处理上一项操作，请稍后再试。',
	stale: '目标配置已更新，请刷新后再操作。', config: '请核对目标类型、应用凭据和回调地址。',
	uci: '无法读取已应用的配置。', profiles: '最多管理 8 个目标。名称限 1 至 48 个字母、数字或下划线。',
	address: '请填写有效的完整 RTMP 或 RTMPS 地址。', no_address: '请先填入本场地址。',
	no_input: '请在收到发送端视频后再切换。', area: '请填写获批的 B 站数字分区 ID。',
	network: '平台连接失败，请检查网络、系统时间和证书。', http: '请求被拒绝，请核对接口权限或回调服务密钥。',
	platform: '平台接口返回错误，请按错误码核对权限、签名和参数。',
	response: '平台响应与接入文档不符，请核对获批接口。',
	unknown_start: '无法确认开播结果。请到平台核实。确认未开播或已结束后，再清除本次记录。',
	oauth: '账号授权无效或已过期，请重新扫码。', denied: '授权被拒绝、撤销或已过期。',
	callback: '回调与当前请求不匹配，请核对完整内容。', expired: '本次操作已超时，请重新发起。',
	already_live: '直播间已在直播中。插件不会接管或关闭已有直播。',
	wrong_room: '账号与指定的 B 站直播间不符，请核对完整房间号或重新授权正确的账号。',
	changed: '账号或房间状态在确认期间发生了变化，已停止本次操作。',
	duplicate: '同一个地址或直播间已有正在工作的目标，请先暂停重复的配置。',
	banned: '平台限制了当前房间开播。', ended: '平台会话已结束，请检查房间状态。',
	broker_config: '需要 HTTPS 回调服务和独立的路由器密钥。', broker: '回调服务响应不匹配。',
	close_failed: '关播尚未确认，服务会重试。请在平台核实，并保持授权应用在线。',
	orphan: '有待核实的旧会话。请恢复对应应用配置，以便按原场次关播。',
	disconnect: '输出连接中断。', slow: '输出积压，已断开该路以保护其他目标。',
	no_progress: '连续两分钟没有转推进度，已请求关闭插件创建的该场直播。请检查网络和平台权限。',
	input: '输入端异常，请检查监听端口、推流软件设置和 FFmpeg。',
	timeout: '连接或媒体进度超时。', stalled: '发送端没有继续发送视频帧。',
	dns: '推流服务器域名无法解析。', refused: '服务器拒绝连接，请确认地址和端口。',
	rejected: '平台拒绝推流，请核对密钥和直播资格。', tls: '加密连接建立失败，请检查证书和系统时间。',
	ffmpeg: 'FFmpeg 或所需协议不可用。', codec: '未识别可转推的 H.264 关键帧或音视频不兼容。',
	internal: '处理目标时发生异常，请查看 ConsoleLive 服务状态。'
};

function text(tag, value, attrs = {}) {
	const node = E(tag, attrs);
	node.textContent = value;
	return node;
}

function humanError(data) {
	return (errors[data.error] || '请求未完成，请检查服务。') +
		(Number.isInteger(data.code) ? '（错误码 ' + data.code + '）' : '');
}

function button(label, fn, cls = '') {
	const node = text('button', label, { type: 'button', class: 'btn ' + cls, style: 'margin:.25em .5em .25em 0' });
	node.addEventListener('click', async () => {
		node.disabled = true;
		try {
			await fn();
		} catch (err) {
			ui.addNotification(null, text('p', err.userMessage || '操作失败，请检查管理权限和服务状态。'), 'error');
		} finally {
			node.disabled = false;
		}
	});
	return node;
}

async function control(row, action, value = '') {
	const result = await command(action, row.id, row.revision, value);
	if (!result.ok) throw { userMessage: humanError(result) };
	return result;
}

function codeMatrix(rows) {
	if (!Array.isArray(rows) || rows.length < 29 || rows.length > 185) return null;
	const side = rows.length;
	const size = Math.max(2, Math.floor(360 / side));
	const canvas = E('canvas', { width: side * size, height: side * size, role: 'img',
		'aria-label': '账号或开播授权二维码', style: 'max-width:100%;height:auto;image-rendering:pixelated' });
	const context = canvas.getContext('2d');
	if (!context) return null;
	context.fillStyle = '#fff';
	context.fillRect(0, 0, side * size, side * size);
	context.fillStyle = '#000';
	rows.forEach((line, y) => {
		for (let x = 0; x < side; x++)
			if (line[x] === '#') context.fillRect(x * size, y * size, size, size);
	});
	return canvas;
}

function secureField(label, placeholder) {
	return E('input', { type: 'password', placeholder, 'aria-label': label, autocomplete: 'new-password',
		autocapitalize: 'off', spellcheck: 'false', style: 'width:100%' });
}

function stage(row) {
	const address = secureField('本场完整推流地址', 'rtmps://…');
	const clear = () => {
		address.value = '';
		ui.hideModal();
	};
	ui.showModal('设置本场地址', [
		text('p', '只填平台发放的完整地址。保存后立即启用该路，等待视频最多 10 分钟。停播或暂停后清除。'),
		address,
		E('div', { class: 'right' }, [
			button('取消', clear),
			button('启用本场地址', async () => {
				await control(row, 'stage', address.value.trim());
				clear();
			}, 'cbi-button-action')
		])
	]);
}

async function authorize(row) {
	const info = await control(row, 'show');
	const oauth = info.kind === 'oauth';
	const input = secureField('授权回调', oauth ? '粘贴包含 code 和 state 的完整回调网址' : '粘贴本场已验证的开播回调 JSON');
	const timer = E('p');
	const end = Date.now() + info.seconds * 1000;
	const link = text('a', oauth ? '在浏览器中打开 B 站授权页' : '在浏览器中确认开播', {
		target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer'
	});
	const url = new URL(info.desktop || info.link);
	if (url.protocol !== 'https:' || !/(^|\.)bilibili\.com$/i.test(url.hostname))
		throw { userMessage: '授权链接域名异常。' };
	link.href = url.href;
	const close = () => {
		input.value = '';
		link.removeAttribute('href');
		ui.hideModal();
	};
	const qr = codeMatrix(info.qr);
	const children = [
		text('p', oauth ? '使用手机浏览器扫码登录。授权页面由 B 站提供。' : '请核对房间与分区。确认后路由器会申请本场地址并推流。'),
		qr || text('p', '无法生成二维码，可使用下方链接。'),
		E('p', {}, [link]), timer,
		text('p', info.automatic ? '等待回调服务自动返回。也可手动提交获批应用收到的回调。' :
			'未配置回调服务，请手动提交获批应用收到的回调。'),
		input, E('div', { class: 'right' }, [
			button('关闭窗口', close),
			button('提交回调', async () => {
				await control(row, 'submit', input.value.trim());
				close();
			}, 'cbi-button-action')
		])
	];
	ui.showModal(oauth ? '授权哔哩哔哩主播账号' : '确认本场开播', children);
	const tick = window.setInterval(() => {
		if (!timer.isConnected) {
			window.clearInterval(tick);
			input.value = '';
			return;
		}
		const left = Math.ceil((end - Date.now()) / 1000);
		timer.textContent = '本次授权剩余 ' + Math.max(0, left) + ' 秒';
		if (left <= 0) close();
	}, 1000);
	return list => {
		if (!timer.isConnected) return false;
		if (list.some(r => r.revision === row.revision && r.challenge === info.kind)) return true;
		close();
		return false;
	};
}

function copyTitle(row) {
	return button('复制标题', async () => {
		try {
			await navigator.clipboard.writeText(row.title);
			ui.addNotification(null, text('p', '已复制标题。'), 'info');
		} catch (err) {
			const field = E('input', { type: 'text', readonly: 'readonly', style: 'width:100%' });
			field.value = row.title;
			ui.showModal('请手动复制标题', [field, button('关闭', () => ui.hideModal())]);
			field.select();
		}
	});
}

function trafficGraph() {
	const caption = E('div');
	const canvas = E('canvas', { width: 960, height: 144, tabindex: 0,
		'aria-label': '近期输入和各路输出码率，可用左右方向键查看历史读数',
		style: 'width:100%;height:8rem;display:block;background:#121419;border-radius:8px;cursor:crosshair' });
	const context = canvas.getContext('2d');
	const root = E('details', { hidden: 'hidden', style: 'margin:.75em 0' }, [
		text('summary', '实时码率（最近两分钟）'),
		text('div', '蓝色为发送端输入，绿色为各路推流合计估算。仅保留本页打开期间的读数。'),
		canvas, caption
	]);
	let publisher = '';
	let points = [];
	let cursor = null;
	const width = canvas.width, height = canvas.height;
	const speed = value => (value / 1000).toFixed(2) + ' Mb/s';
	function draw() {
		if (!context || !points.length || !root.open) return;
		const last = points[points.length - 1];
		const max = Math.max(1000, ...points.map(p => Math.max(p.input, p.output)));
		const x = p => width * (1 - (last.time - p.time) / 120);
		const y = value => height - 8 - (height - 16) * value / max;
		context.clearRect(0, 0, width, height);
		context.fillStyle = '#ffffff27';
		for (let i = 1; i < 4; i++) {
			context.fillRect(0, height * i / 4, width, 1);
			context.fillRect(width * i / 4, 0, 1, height);
		}
		for (const [key, color] of [['input', '#2B9BFF'], ['output', '#2FD18D']]) {
			context.beginPath();
			context.lineWidth = 3;
			context.strokeStyle = color;
			let previous = 0;
			for (const p of points) {
				if (p.time - previous > 6) context.moveTo(x(p), y(p[key]));
				else context.lineTo(x(p), y(p[key]));
				previous = p.time;
			}
			context.stroke();
		}
		const current = points[cursor] || last;
		context.fillStyle = '#ffffffb0';
		context.fillRect(Math.min(width - 2, x(current)), 0, 2, height);
		caption.textContent = new Date(current.time * 1000).toLocaleTimeString() +
			'  输入 ' + speed(current.input) + '  推流合计 ' + speed(current.output) + '  图顶 ' + speed(max);
	}
	canvas.addEventListener('pointermove', ev => {
		if (!points.length) return;
		const rect = canvas.getBoundingClientRect();
		const at = points[points.length - 1].time - 120 * (1 - (ev.clientX - rect.left) / rect.width);
		cursor = points.reduce((best, point, i) =>
			Math.abs(point.time - at) < Math.abs(points[best].time - at) ? i : best, 0);
		draw();
	});
	canvas.addEventListener('keydown', ev => {
		if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') return;
		ev.preventDefault();
		const start = cursor == null ? points.length - 1 : cursor;
		cursor = Math.max(0, Math.min(points.length - 1, start + (ev.key === 'ArrowLeft' ? -1 : 1)));
		draw();
	});
	for (const event of ['pointerleave', 'blur'])
		canvas.addEventListener(event, () => { cursor = null; draw(); });
	root.addEventListener('toggle', draw);
	function update(panel, total) {
		if (panel.publisher !== publisher) {
			points = [];
			cursor = null;
			publisher = panel.publisher;
		}
		root.hidden = !publisher || !context;
		if (root.hidden || points[points.length - 1]?.time === panel.updated) return;
		points.push({ time: panel.updated, input: panel.input_kbps || 0, output: total });
		while (points.length > 121 || panel.updated - points[0].time > 120) {
			points.shift();
			if (cursor != null) cursor = Math.max(0, cursor - 1);
		}
		draw();
	}
	return { root, update };
}

// A profile can be complete for chat without being a broadcast destination.
// This is a local configuration check. Only the platform can grant permission.
function missingBroadcastSettings(biz, area) {
	return !biz?.trim() || !biliArea(area);
}
const broadcastHelp = '仅接收弹幕无需启用目标。要开播，请先在「直播目标」编辑此应用，填写获批的业务码和分区。';

function livePanel(writable) {
	const summary = E('strong', { class: 'cl-studio-summary' });
	const alert = text('div', '', { class: 'cl-studio-alert' });
	const cards = E('div', { class: 'cl-studio-grid' });
	const chart = trafficGraph();
	const events = E('div', { class: 'cl-studio-events' });
	const recent = E('details', { class: 'cl-studio-recent' }, [text('summary', '本次服务最近 20 条事件'), events]);
	const root = E('div', { class: 'cl-studio', hidden: 'hidden' }, [summary, alert, chart.root, cards, recent]);
	const contents = new Map();
	let autoOpen = null;
	let authVisible = null;

	async function show(row) {
		authVisible = await authorize(row);
	}
	function buttons(row, panel, incomplete) {
		const actions = [];
		const busy = ['starting', 'authorizing', 'closing'].includes(row.state);
		if (!writable) return actions;
		if (row.challenge === 'oauth' || row.challenge === 'grant')
			actions.push(button('显示二维码', () => show(row), 'cbi-button-action'));
		else if (row.pending_start) {
			if (row.authorized && row.state !== 'checking')
				actions.push(button('读取房间', () => control(row, 'inspect')));
			actions.push(button('已核实未开播或已结束', async () => {
				if (window.confirm('清除这次结果未知的开播记录，并暂停该目标？请先到 B 站确认没有仍在进行的直播。'))
					await control(row, 'ack');
			}));
		}
		else if (!busy && row.kind === 'bili' && !row.owned) {
			actions.push(button(row.authorized ? '重新授权' : '授权主播账号', async () => {
				await control(row, 'login');
				autoOpen = { revision: row.revision, until: Date.now() + 20000 };
			}));
			if (row.authorized && row.state !== 'checking')
				actions.push(button('读取房间', () => control(row, 'inspect')));
			if (row.authorized) actions.push(button('清除本机授权', async () => {
				if (window.confirm('暂停该目标并清除路由器保存的账号令牌？')) await control(row, 'forget');
			}));
		}
		if (row.kind === 'temporary' && !busy)
			actions.push(button(row.staged ? '更换本场地址' : '填写本场地址', () => stage(row)));
		if (!incomplete && !busy && !row.challenge && !row.enabled && row.kind !== 'temporary' && row.error !== 'unknown_start')
			actions.push(button('启用', () => control(row, 'start'), 'cbi-button-action'));
		if (!incomplete && !row.pending_start && (row.state === 'retry' || row.state === 'error' || row.error === 'close_failed'))
			actions.push(button(row.state === 'closing' ? '重试关播' : '重试', async () => {
				if (row.error !== 'unknown_start' || window.confirm('请先确认上次直播没有开启或已在平台关闭。重新申请本场授权？'))
					await control(row, 'retry');
			}));
		if (row.error === 'close_failed' || row.error === 'orphan' ||
				(row.owned && row.error === 'unknown_start'))
			actions.push(button('已在平台关播', async () => {
				if (window.confirm('仅在已亲自确认该场直播已结束后继续。清除记录会停止自动重试关播。'))
					await control(row, 'ack');
			}));
		if (!incomplete && panel.input && !busy && !row.challenge && row.error !== 'unknown_start' && (row.kind !== 'temporary' || row.staged))
			actions.push(button('切换到此路', async () => {
				if (window.confirm('这一路出现输出进度后，将暂停其他目标并请求关闭插件创建的其他直播。继续切换？'))
					await control(row, 'only');
			}));
		if ((row.enabled || row.challenge) && row.state !== 'closing')
			actions.push(button(row.owned ? '停止并关播' : '暂停', async () => {
				if (!row.owned || window.confirm('停止该路并请求关闭插件创建的本场直播？'))
					await control(row, 'stop');
			}, 'cbi-button-negative'));
		if (row.title) actions.push(copyTitle(row));
		return actions;
	}
	function card(row, panel) {
		let view = contents.get(row.id);
		if (!view) {
			view = { heading: E('strong'), metric: E('div', { class: 'cl-telemetry' }),
				room: E('div', { class: 'cl-meta' }), warn: E('div', { class: 'cl-account-error' }),
				controls: E('div', { class: 'cl-studio-actions' }) };
			view.node = E('div', { class: 'cl-studio-card' },
				[view.heading, view.metric, view.room, view.warn, view.controls]);
			contents.set(row.id, view);
			cards.appendChild(view.node);
		}
		view.node.dataset.state = row.state || '';
		view.heading.textContent = row.label + '  (' + (kinds[row.kind] || '未知配置') + ')';
		const notes = [states[row.state] || row.state];
		if (panel.switch === row.id) notes.push('等待此路接替');
		if (row.bitrate) notes.push(row.bitrate + ' kb/s');
		if (row.duration) notes.push(row.duration + ' 秒');
		if (row.sent_kib) notes.push((row.sent_kib / 1024).toFixed(1) + ' MiB');
		if (row.retries) notes.push('重连 ' + row.retries + ' 次');
		if (row.retry_in) notes.push(row.retry_in + ' 秒后重连');
		if (row.hold) notes.push('保留 ' + row.hold + ' 秒');
		if (row.expires) notes.push('地址剩余 ' + row.expires + ' 秒');
		view.metric.textContent = notes.join('  ');
		const incomplete = writable && row.kind === 'bili' && !row.owned && !row.pending_start &&
			!row.challenge && !['orphan', 'close_failed', 'unknown_start'].includes(row.error) &&
			missingBroadcastSettings(uci.get('consolelive', row.id, 'biz_code'), row.area);
		view.room.textContent = [row.kind === 'bili' && row.authorized ? '主播账号已授权' : '',
			platform[row.platform], row.room && '房间 ' + row.room, row.room_title,
			row.area && '分区 ' + row.area, row.title && '预设标题 ' + row.title,
			incomplete && broadcastHelp].filter(Boolean).join('  ');
		view.warn.textContent = row.error ? humanError(row) : '';
		const layout = [row.revision, row.state, row.challenge, row.enabled, row.owned, row.authorized,
			row.staged, row.pending_start, row.error, panel.input, incomplete].join('/');
		if (view.key !== layout) {
			view.controls.replaceChildren(...buttons(row, panel, incomplete));
			view.key = layout;
		}
	}

	async function refresh() {
		const panel = await readStudio().catch(() => ({}));
		root.hidden = !panel.active;
		const rows = Array.isArray(panel.targets) ? panel.targets : [];
		if (authVisible && !authVisible(rows)) authVisible = null;
		if (!panel.active) return;
		const sending = rows.filter(row => row.state === 'sending');
		const kbps = sending.reduce((n, row) => n + (row.bitrate || 0), 0);
		chart.update(panel, kbps);
		const log = Array.isArray(panel.events) ? panel.events : [];
		recent.hidden = !log.length;
		events.replaceChildren(...log.map(entry => text('div', [
			new Date(entry.at * 1000).toLocaleTimeString(), entry.id, states[entry.state],
			errors[entry.error]
		].filter(Boolean).join('  '))));
		summary.textContent = '直播管理  ' + sending.length + ' / ' + rows.length + ' 路推流中' +
			(kbps ? '  合计约 ' + kbps + ' kb/s' : '') +
			(panel.sessions ? '  已连接 ' + panel.sessions + ' 场' : '');
		const warnings = [];
		if (Date.now() / 1000 - panel.updated > 12) warnings.push('状态长时间未更新，请检查服务。');
		if (panel.error) warnings.push(errors[panel.error]);
		if (panel.input_error) warnings.push(errors[panel.input_error]);
		if (panel.http_error) warnings.push('预览端口 18080 无法监听，其他输出仍可使用。');
		if (panel.closing?.length) warnings.push('以下旧配置仍有关播记录，请到平台核实并恢复原配置。' + panel.closing.join('、'));
		if (!rows.length) warnings.push('请在下方添加目标并保存应用。');
		alert.textContent = warnings.join(' ');
		for (const [id, item] of contents) {
			if (!rows.some(row => row.id === id)) {
				item.node.remove();
				contents.delete(id);
			}
		}
		for (const row of rows) card(row, panel);
		if (autoOpen && Date.now() >= autoOpen.until) autoOpen = null;
		const login = autoOpen && rows.find(r => r.revision === autoOpen.revision && r.challenge === 'oauth');
		if (login && !authVisible) {
			autoOpen = null;
			try { await show(login); } catch (err) {
				ui.addNotification(null, text('p', err.userMessage || '请点显示二维码重试。'), 'error');
			}
		}
	}
	return { root, refresh };
}

function diagnostics() {
	const output = E('div', { role: 'status' });
	const panel = E('div', { class: 'cl-diagnostics', id: 'cl-diagnostics', hidden: 'hidden' }, [output]);
	const toggle = button('', async () => {
		panel.hidden = !panel.hidden;
		toggle.setAttribute('aria-expanded', String(!panel.hidden));
		if (panel.hidden) return;
		output.textContent = '正在检查路由器…';
		const d = await readDiagnostics().catch(() => null);
		if (!d || d.enabled == null) {
			output.textContent = '无法读取诊断信息，请检查权限后重试。';
			return;
		}
		const lines = [];
		if (!d.ffmpeg) lines.push('未找到 FFmpeg。');
		if (!d.python3) lines.push('当前模式需要 Python 3。');
		if (d.mode === 'studio' && !d.qrencode) lines.push('缺少 qrencode，授权时请使用链接。');
		if (d.configured === false) lines.push('请填写发送端的局域网 IPv4 地址并确认授权。');
		else if (!d.neighbor) lines.push('邻居表中未找到发送端。请检查设备是否在线，并核对 IP 地址。');
		if (d.enabled === false) lines.push('转推已关闭。');
		else if (!d.mode) lines.push('转推缺少有效的去向。请选择输出方式，然后点击「保存并应用」。');
		else {
			if (d.ps5_redirect) lines.push('已开启 PS5 原生播送接收：来自配置地址的 TCP 1935 会转到本机 11935。');
			if (d.ps5_redirect && d.ps5_chat) lines.push('已开启 PS5 弹幕显示：来自配置地址的 TCP 6667 会转到本机，主机弹幕不会发往 Twitch 聊天室。');
			lines.push(d.matched == null ? '未发现输入访问规则。请检查网络和服务状态。' :
				'发往本机 11935 端口并通过来源检查的数据包共 ' + d.matched + ' 个。');
			if (d.matched === 0)
				lines.push(d.ps5_redirect
					? '还没有收到重定向后的连接。请确认 PS5 已开始播送，且地址与配置一致。'
					: '请核对发送端的接收地址。即使计数为零，PS5 仍可能在对外直播，请在主机控制中心确认。');
			lines.push(({ listening: '等待推流软件连接本机 11935。', connected: '已建立到 11935 的 IPv4 连接。',
				closed: '暂未发现 11935 监听或连接。' })[d.port] || '无法读取端口。');
		}
		lines.push('可用内存约 ' + d.memory + ' MiB。');
		if (d.owned) lines.push('有 ' + d.owned + ' 个平台会话记录。状态异常时请核实平台是否仍在直播。');
		output.replaceChildren(...lines.map(line => text('div', line)));
	});
	toggle.append(setup.icon('pulse'), '故障诊断');
	toggle.setAttribute('aria-controls', panel.id);
	toggle.setAttribute('aria-expanded', 'false');
	toggle.classList.add('cl-diagnose');
	return { toggle, panel };
}

function biliArea(value) {
	const valid = /^[1-9][0-9]{0,9}$/;
	if (!value || valid.test(value.trim())) return (value || '').trim();
	try {
		const link = new URL(value);
		const ids = link.searchParams.getAll('areaId');
		if (link.protocol === 'https:' && link.hostname === 'live.bilibili.com' &&
				!link.username && !link.password && ids.length === 1 && valid.test(ids[0]))
			return ids[0];
	} catch (err) { /* A malformed link must not become a saved ID. */ }
	return null;
}

function profiles(main, changed) {
	const container = main.taboption('media', form.SectionValue, '_targets', form.GridSection, 'target', '直播目标',
		'每个目标对应一路直播。配置名可用字母、数字和下划线。修改正在直播的目标会中断这一路。');
	container.depends('mode', 'studio');
	const section = container.subsection;
	section.anonymous = false;
	section.addremove = true;
	let editing = null;
	section.modaltitle = id => editing === 'bili' ? '配置哔哩哔哩应用'
		: editing === 'douyin' ? '连接抖音开播设备' : '直播目标 ' + id;
	section.addbtntitle = '添加目标';
	const renderTable = section.render.bind(section);
	section.render = async function(...args) {
		const node = await renderTable(...args);
		const name = node.querySelector('thead th:first-child');
		if (name) name.textContent = '配置名';
		for (const input of node.querySelectorAll('td input[type="checkbox"]')) {
			const id = input.closest('[data-section-id]')?.dataset.sectionId || '';
			input.setAttribute('aria-label', '自动启用 ' + id);
		}
		const table = node.querySelector('.cbi-section-table');
		if (table && !this.cfgsections().length) table.hidden = true;
		return node;
	};
	const renderModal = section.renderMoreOptionsModal.bind(section);
	section.renderMoreOptionsModal = async function(...args) {
		await renderModal(...args);
		const modal = this.getActiveModalMap()?.closest('.cbi-modal');
		if (modal) {
			modal.classList.add('cl-target-modal');
			setup.passwordButtons(modal);
			if (editing) {
				modal.classList.add('cl-credentials');
				if (editing === 'bili') {
					const options = ['expected_room', 'broker', 'broker_key'].map(k => modal.querySelector('[data-name="' + k + '"]'));
					const details = E('details', { class: 'cl-account-extra' }, [
						text('summary', '限定房间和自动回调（可选）')
					]);
					options[0].before(details);
					details.append(...options);
					details.open = options.some(row => !!row.querySelector('input').value);
				}
				for (const field of modal.querySelectorAll('.cbi-value')) {
					const input = field.querySelector('input');
					const title = field.querySelector('.cbi-value-title');
					const help = field.querySelector('.cbi-value-description');
					if (!input || !title) continue;
					if (input.classList.contains('cbi-input-invalid') && !input.value)
						input.classList.add('cl-unedited');
					input.addEventListener('input', () => input.classList.remove('cl-unedited'));
					if (help) {
						help.id = input.id + '-help';
						input.setAttribute('aria-describedby', help.id);
					}
				}
				modal.querySelector('.button-row > button:last-child')?.addEventListener('click', () => {
					for (const input of modal.querySelectorAll('.cl-unedited')) input.classList.remove('cl-unedited');
				}, true);
			}
			const enabled = modal.querySelector('[data-name="enabled"] input[type="checkbox"]');
			if (enabled) enabled.setAttribute('aria-label', '自动启用');
			const cancel = modal.querySelector('.button-row > button:first-child');
			if (cancel) cancel.textContent = '取消';
			const save = modal.querySelector('.button-row > button:last-child');
			if (save && save !== cancel) save.textContent = '保存';
		}
	};
	const renderAdd = section.renderSectionAdd.bind(section);
	section.renderSectionAdd = function(...args) {
		const row = renderAdd(...args);
		const name = row.querySelector('input');
		if (name) {
			name.setAttribute('aria-label', '新目标配置名');
			name.placeholder = '配置名，例如 bili_1';
			name.maxLength = 48;
		}
		return row;
	};
	const add = section.handleAdd.bind(section);
	section.handleAdd = function(ev, name) {
		if (!/^[a-zA-Z0-9_]{1,48}$/.test(name || '') || this.cfgsections().length >= 8) {
			ui.addNotification(null, text('p', errors.profiles), 'error');
			return Promise.resolve();
		}
		return add(ev, name);
	};
	// The same UCI profile is used for login, chat and video. In the account
	// dialog expose only credentials, leaving any broadcast settings intact.
	section.addModalOptions = function(s, id) {
		if (!editing) {
			// An approved mobile host is not shipped with this package. Only
			// existing device targets can use or edit this integration.
			if (this.map.data.get('consolelive', id, 'kind') !== 'douyin') {
				const type = s.children.find(field => field.option === 'kind');
				type.keylist = [];
				type.vallist = [];
				for (const [key, label] of Object.entries(kinds))
					if (key !== 'douyin') type.value(key, label);
			} else {
				s.description = '此目标需要自备获批的手机应用和配套服务。普通抖音 App 无法响应。';
			}
			return;
		}
		if (this.map.addedSection === id) {
			this.map.data.set('consolelive', id, 'kind', editing);
			this.map.data.set('consolelive', id, 'enabled', '0');
		}
		const names = editing === 'bili'
			? ['label', 'bili_client', 'bili_secret', 'redirect', 'expected_room', 'broker', 'broker_key']
			: ['label', 'broker', 'broker_key'];
		s.children = s.children.filter(o => names.includes(o.option));
		for (const field of s.children) {
			field.deps = [];
			if (editing === 'douyin' && field.option !== 'label') field.rmempty = false;
			if (field.option === 'broker')
				field.description = editing === 'bili'
					? '选填。填配套服务的 HTTPS 根地址可自动接收授权结果。留空时手动提交回调。'
					: '配套服务的 HTTPS 根地址，例如 https://live.example.org。';
			if (field.option === 'broker_key')
				field.description = editing === 'bili'
					? '使用配套服务时填写 ROUTER_KEY，至少 32 个字符。' : '填写服务端 ROUTER_KEY，至少 32 个字符。';
			if (!field.rmempty) {
				field.title += '（必填）';
				field.placeholder = field.option === 'redirect' ? 'https://live.example.org/bili/oauth' : '';
			}
		}
		s.description = editing === 'bili'
			? '填写开放平台登记的应用信息。保存并应用后，点击「授权主播账号」。'
			: '手机端需使用接入抖音开播 SDK 的获批应用。填写配套服务的连接信息，保存后请点「保存并应用」。';
		// LuCI normally resets the entire parent on a modal save. Refresh just
		// the grid so unsaved publisher, chat and other account edits survive.
		s.map.accountDialog = true;
		s.map.parent = null;
	};
	const dismiss = section.handleModalCancel.bind(section);
	section.handleModalCancel = async function(map, ev, saved) {
		const old = this.getActiveModalMap();
		await dismiss(map, ev, saved);
		if (old && !document.body.classList.contains('modal-overlay-active'))
			for (const input of old.querySelectorAll('input.cbi-input-password')) input.value = '';
		if (map.accountDialog && saved) await redraw();
	};
	async function redraw() {
		const old = main.map.root.querySelector('#cbi-consolelive-target');
		const flags = new Map(Array.from(old.querySelectorAll('td input[type="checkbox"]'), el => [el.id, el.checked]));
		await section.load();
		const grid = await section.render();
		for (const flag of grid.querySelectorAll('td input[type="checkbox"]'))
			if (flags.has(flag.id)) flag.checked = flags.get(flag.id);
		old.replaceWith(grid);
		main.map.checkDepends();
		await changed();
	}
	let o = section.option(form.Flag, 'enabled', '自动启用');
	o.default = '0';
	o.rmempty = false;
	o.editable = true;
	o.validate = function(id) {
		if (this.formvalue(id) !== '1') return true;
		const read = name => this.map.lookupOption(name, id)?.[0]?.formvalue(id) ??
			this.map.data.get('consolelive', id, name);
		return read('kind') !== 'bili' || !missingBroadcastSettings(read('biz_code'), read('area')) || broadcastHelp;
	};
	o = section.option(form.ListValue, 'kind', '目标类型');
	Object.entries(kinds).forEach(([key, label]) => o.value(key, label));
	o.default = 'rtmp';
	o.rmempty = false;
	function field(option, title, description, choices, required = false, password = false) {
		const f = section.option(form.Value, option, title, description);
		f.modalonly = true;
		f.rmempty = !required;
		f.password = password;
		for (const kind of choices || []) f.depends('kind', kind);
		return f;
	}
	field('label', '显示名称', '留空时显示配置名。').datatype = 'maxlength(48)';
	field('title', '预设标题', '用于本地复制、推流元数据及移动端确认。平台标题以官方界面为准。').datatype = 'maxlength(80)';
	field('url', '推流地址', '填写完整 RTMP 或 RTMPS 地址，或填服务器地址并在下一项填写推流码。', ['rtmp'], true, true)
		.validate = (id, v) => /^rtmps?:\/\/[^\s/@#]+(?:\/[^\s#]*)?$/.test(v) || errors.address;
	field('key', '推流码（密钥）', null, ['rtmp'], false, true);
	field('bili_client', '应用 ID（Client ID）', '填写哔哩哔哩开放平台分配的应用 ID。', ['bili'], true);
	field('bili_secret', '应用密钥（Client Secret）', '只填写自己管理的应用密钥。路由器会明文保存该密钥。', ['bili'], true, true);
	field('redirect', '授权回调地址', '填写应用已登记的完整 HTTPS 回调地址。', ['bili'], true)
		.validate = (id, v) => /^https:\/\/[^\s/?#@]+\/[^\s?#]*$/.test(v) || '请填写不带查询参数的 HTTPS 回调路径';
	field('expected_room', '限定直播间（可选）', '填写「读取房间」显示的完整房间号。账号不符时禁止开播和采集该账号的官方弹幕。请勿填短号。', ['bili'])
		.validate = (id, v) => !v || /^[1-9][0-9]{0,19}$/.test(v) || '请输入完整数字房间号';
	field('biz_code', 'B 站业务码', '一键开播需要从运营方获取。仅用于弹幕授权时可留空并关闭自动启用。', ['bili']);
	const area = field('area', '直播分区',
		'哔哩哔哩应用填写获批的二级分区 ID，或粘贴包含 areaId 的分区链接。其他服务按需填写。', ['bili', 'douyin', 'external']);
	const writeArea = area.write;
	area.validate = function(id, v) {
		const kind = this.map.lookupOption('kind', id)?.[0]?.formvalue(id);
		if (kind === 'bili') return biliArea(v) !== null || errors.area;
		return !v || v.length <= 32 || '分区名最多 32 个字符';
	};
	area.write = function(id, v) {
		const kind = this.map.lookupOption('kind', id)?.[0]?.formvalue(id);
		return writeArea.call(this, id, kind === 'bili' ? biliArea(v) : v);
	};
	o = section.option(form.ListValue, 'encoding', 'B 站开关播请求格式', '按获批接口约定选择。不会自动重复开播请求。');
	o.value('form', '表单');
	o.value('json', 'JSON');
	o.default = 'form';
	o.depends('kind', 'bili');
	o.modalonly = true;
	const broker = field('broker', '回调服务根地址',
		'示例 https://live.example.org 或本机回环 http://127.0.0.1:18087。B 站可留空并手动提交回调。', ['bili', 'douyin', 'external']);
	broker.validate = function(id, v) {
		const kind = this.map.lookupOption('kind', id)?.[0]?.formvalue(id) || this.map.data.get('consolelive', id, 'kind');
		const required = kind === 'douyin' || kind === 'external';
		return (!v && !required) || /^(?:https:\/\/[^\s/?#@]+|http:\/\/127\.0\.0\.1(?::\d{1,5})?)(?:\/[^\s?#]*)?$/.test(v) || errors.broker_config;
	};
	field('broker_key', '回调服务路由器密钥', '填写服务端 ROUTER_KEY，至少 32 个字符。', ['bili', 'douyin', 'external'], false, true)
		.validate = function(id, v) {
			const configured = this.map.lookupOption('broker', id)?.[0]?.formvalue(id);
			return (!configured && !v) || (!!configured && /^[a-zA-Z0-9._~-]{32,256}$/.test(v)) || errors.broker_config;
		};
	return {
		async edit(kind, id) {
			if (editing || !['bili', 'douyin'].includes(kind) || (kind === 'douyin' && !id)) return;
			editing = kind;
			try {
				if (id) return await section.renderMoreOptionsModal(id);
				let name = kind;
				for (let i = 2; main.map.data.get('consolelive', name); i++) name = kind + '_' + i;
				await section.handleAdd(null, name);
			} finally {
				editing = null;
			}
		},
		async remove(id) {
			if (!window.confirm('移除「' + id + '」及其直播目标？应用后会清除本机授权。使用此配置的弹幕来源也需重新选择。')) return;
			main.map.data.remove('consolelive', id);
			await main.map.data.save();
			await redraw();
		}
	};
}

return baseclass.extend({ livePanel, diagnostics, profiles, codeMatrix, secureField, button, text, humanError });
