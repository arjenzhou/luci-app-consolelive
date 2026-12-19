'use strict';
'require view';
'require form';
'require tools.widgets as widgets';
'require rpc';
'require poll';
'require uci';

const hostStatus = rpc.declare({ object:'consolelive', method:'status', expect:{ '':{} } });
const getStatus = rpc.declare({ object:'livepanel', method:'status', expect:{ '':{} } });
const act = rpc.declare({
	object:'livepanel', method:'control', params:['action', 'input'], expect:{ '':{} }
});
const errors = {
	certificate:'未读到默认 HTTPS 证书。请在已验证的浏览器中核对证书 SHA-256 指纹的前 32 个字符，不一致时请勿输入配对码。',
	main_offline:'主直播已经结束或已切换，请确认当前场次后重试。',
	stopped:'请在下方启用看板服务，保存并应用后等待几秒。',
	permission:'请核对本场许可和平台授权范围。',
	network:'所选网络暂时没有可用的私有 IPv4 地址，请核对网络设置。',
	peer:'请填写所选局域网内另一台设备的 IPv4 地址。',
	no_source:'先开始演示，或接入已获授权的消息源。',
	demo_busy:'请先结束演示，再启用真实来源。演示配对会一并结束。',
	busy:'请先结束当前会话，等待几秒再试。',
	expired:'本场授权已过期，请重新授权。',
	callback:'回调地址或校验码不匹配，请粘贴本次授权后的完整地址。',
	plaintext:'使用明文 RTMP 需要额外确认，请优先使用 RTMPS。',
	port:'无法打开接收端口，请检查所选局域网和端口占用。',
	invalid:'请核准所有必填项和地址格式。'
};
const labels = {
	off:'未启用', pending:'等待授权', connecting:'正在连接', live:'已连接', waiting:'等待连接',
	timeout:'连接超时', expired:'授权过期', ended:'本场已结束', offline:'未开播或受限',
	close_failed:'已清屏，请核对项目是否结束', wrong_room:'授权房间不符', permission:'核对平台权限', upstream:'平台连接失败',
	missing:'缺少长连接依赖', invalid:'返回格式不符', starting:'正在读取画面', sending:'正在推流',
	ffmpeg:'转推中断，请核对输入格式与目标', port:'端口不可用'
};
const names = { bili:'B 站', douyin:'抖音', video:'临时转推', demo:'演示' };

function txt(tag, content, cls) {
	const el = E(tag, cls ? { class:cls } : {});
	el.textContent = content;
	return el;
}
function box(cls, children) { return E('div', { class:cls }, children); }
function button(name, cls, callback) {
	const el = txt('button', name, 'cbi-button lp-button ' + (cls || ''));
	el.type = 'button';
	el.addEventListener('click', callback);
	return el;
}
let serialField = 0;
function field(label, placeholder, type) {
	const input = E('input', { class:'cbi-input-text', type:type || 'text',
		placeholder:placeholder || '', spellcheck:'false', autocomplete:type === 'password' ? 'new-password' : 'off' });
	input.id = 'lp-input-' + (++serialField);
	const caption = txt('label', label);
	caption.htmlFor = input.id;
	const node = E('div', { class:'lp-field' }, [caption, input]);
	return { input, node, val:() => input.value.trim() };
}
function confirmBox(content) {
	const input = E('input', { type:'checkbox', autocomplete:'off' });
	return { input, node:E('label', { class:'lp-check' }, [input, txt('span', content)]) };
}
function dashboard(write) {
	const secure = window.location.protocol === 'https:';
	const banner = txt('span', '正在连接', 'lp-badge');
	const notice = E('div', { class:'lp-notice', role:'status', 'aria-live':'polite' });
	const stats = {}, panels = {}, tabs = {};
	const source = txt('span', '', 'lp-muted');
	const latest = box('lp-scroll', []);
	const canAct = write && secure;
	const buttons = [];
	const protectedInputs = [];
	let tab = 'pair', busy = false, status = {}, serial = 0;
	const mode = txt('div', '', 'lp-onboard');
	const alert = message => { notice.textContent = message || ''; };

	function action(name, kind, fn) {
		const el = button(name, kind, fn);
		buttons.push(el);
		return el;
	}
	function copyable(field, label) {
		const copy = button('复制', 'lp-copy', async () => {
			if (!field.input.value) return;
			try {
				await navigator.clipboard.writeText(field.input.value);
				copy.textContent = '已复制';
				window.setTimeout(() => { copy.textContent = '复制'; }, 1800);
			} catch (_) {
				field.input.focus();
				field.input.select();
				alert('浏览器未允许复制，请使用系统的拷贝操作。');
			}
		});
		copy.setAttribute('aria-label', '复制' + label);
		field.input.readOnly = true;
		field.node.appendChild(box('lp-copyrow', [field.input, copy]));
	}
	function temporary(label, placeholder) {
		const f = field(label, placeholder, 'password');
		protectedInputs.push(f.input);
		return f;
	}
	async function call(key, data, done) {
		if (busy || !canAct) return;
		busy = true;
		serial++;
		buttons.forEach(el => el.disabled = true);
		alert('');
		try {
			const answer = await act(key, JSON.stringify(data || {}));
			if (!answer.ok) alert(errors[answer.error] || '操作未完成，请检查服务状态。');
			else if (done) done(answer);
		} catch (_) {
			alert('无法访问看板服务，请检查当前连接和权限。');
		} finally {
			busy = false;
			await refresh();
		}
	}
	const demo = action('开始演示', 'lp-main', () => call(status.demo ? 'demo_stop' : 'demo'));
	const stop = action('停止扩展会话', 'lp-stop', () => call('stop', {}, wipe));
	const clear = action('清空弹幕', '', () => call('clear'));
	const head = box('lp-head', [
		box('lp-headtext', [txt('span', 'ConsoleLive', 'lp-logo'), txt('h2', '直播看板'), banner]),
		box('lp-actions', [demo, stop])
	]);
	let current = '';
	const hostLabel = txt('strong', '读取主直播状态…');
	const hostNote = txt('span', '', 'lp-muted');
	const hostPage = E('a', {class:'lp-return', href:L.url('admin','services','consolelive','main')}, '直播管理');
	const follow = action('随本场结束', '', () => {
		if (status.linked) call('unlink');
		else if (current) call('follow', {session:current});
	});
	const hostRow = box('lp-primary', [
		box('lp-primary-info', [hostLabel, hostNote]), box('lp-actions', [hostPage, follow])
	]);
	const tiles = ['bili', 'douyin', 'video'].map(key => {
		stats[key] = txt('strong', '—');
		return box('lp-stat', [txt('span', names[key]), stats[key]]);
	});
	const top = box('lp-summary', tiles);
	const preview = box('lp-preview', [
		box('lp-row', [txt('h3', '最近弹幕'), source, clear]), latest
	]);

	function select(key) {
		tab = key;
		for (const id in tabs) {
			tabs[id].setAttribute('aria-selected', String(id === key));
			panels[id].hidden = id !== key;
		}
		alert('');
	}
	function section(id, label, children) {
		tabs[id] = button(label, 'lp-tab', () => select(id));
		tabs[id].id = 'lp-tab-' + id;
		tabs[id].setAttribute('role', 'tab');
		tabs[id].setAttribute('aria-controls', 'lp-page-' + id);
		panels[id] = E('section', { id:'lp-page-' + id, role:'tabpanel',
			'aria-labelledby':tabs[id].id, class:'lp-pane' }, children);
	}

	const displayURL = field('手机或电视浏览器', '等待网络就绪');
	copyable(displayURL, '看板地址');
	const viewer = field('显示设备 IPv4', '打开看板后，填入页面显示的地址');
	const pairConsent = confirmBox('这是我控制的屏幕，本场允许在此设备查看。我不会把弹幕再次播出。');
	const pin = txt('output', '', 'lp-pin');
	const paired = txt('span', '');
	const pairButton = action('生成配对码', 'lp-main', () => call('pair',
		{peer:viewer.val(), approved:pairConsent.input.checked}, data => {
			pin.textContent = data.pin.slice(0, 4) + '  ' + data.pin.slice(4);
			pairConsent.input.checked = false;
		}));
	const mark = txt('output', '', 'lp-fingerprint');
	const compare = action('显示证书指纹', '', () => {
		mark.textContent = '';
		call('tv_identity', {}, res => { mark.textContent = res.fingerprint || ''; });
	});
	const android = E('details', {class:'lp-android'}, [
		txt('summary', '安卓电视与串流设备悬浮窗'),
		txt('p', '在安卓设备上打开 ConsoleLive 看板。要与游戏同屏，请授权后点「测试悬浮窗」，45 秒内切换到串流应用或 HDMI。若看不到文字，可在其他设备上选「独立看板」，无需悬浮窗权限。'),
		txt('p', '在客户端点「检查网关」。核对两边的 8 组字符完全一致，再将客户端显示的本机 IP 填入下方。证书不一致时停止配对。'),
		box('lp-actions', [compare, mark]),
		txt('small', '指纹取自默认 uHTTPd 证书。若使用自定义证书，请在可信浏览器中核对实际证书的 SHA-256 前 32 个字符。')
	]);
	section('pair', '设备配对', [
		txt('p', '先开始演示或接入消息源。电脑串流时，在看板网页点「弹幕小窗」。安卓设备可选悬浮窗。只配对自己的设备。'), android,
		box('lp-grid', [displayURL.node, viewer.node]),
		pairConsent.node,
		box('lp-actions', [pairButton, action('撤销配对', '', () => call('revoke')), paired]),
		pin, txt('small', '配对码 2 分钟内有效。每次只允许一台设备，配对最多 2 小时。刷新看板或新增消息源后需重新配对。')
	]);

	const client = field('应用 Client ID', 'B 站开放平台网站应用');
	const secret = temporary('应用 Client Secret', '仅本场使用');
	const redirect = field('已登记的 HTTPS 回调地址', 'https://…');
	const biliRoom = field('自己的直播间号', '完整数字房间号');
	const json = confirmBox('此应用要求心跳使用 JSON（默认使用表单）');
	const approved = confirmBox('应用已获房间信息和消息长连权限，我有权在本场本地查看。');
	const link = E('a', { target:'_blank', rel:'noopener noreferrer', class:'lp-url' }, '前往 B 站授权 ↗');
	const callback = temporary('授权后的完整回调地址', '粘贴含 code 与 state 的完整网址');
	const begin = action('生成授权链接', 'lp-main', () => {
		const args = { client:client.val(), secret:secret.val(), redirect:redirect.val(), room:biliRoom.val(),
			approved:approved.input.checked, encoding:json.input.checked ? 'json' : 'form' };
		secret.input.value = '';
		call('bili_login', args, answer => {
			if (answer.login.startsWith('https://account.bilibili.com/')) link.href = answer.login;
			approved.input.checked = false;
		});
	});
	const finish = action('完成授权并连接', 'lp-main', () => {
		const value = callback.val();
		callback.input.value = '';
		call('bili_finish', {callback:value});
	});
	const authForm = box('lp-stack', [box('lp-grid', [client.node, secret.node, redirect.node, biliRoom.node]),
		json.node, approved.node, box('lp-actions', [begin])]);
	const authNext = box('lp-stack', [link, callback.node, box('lp-actions', [finish])]);
	const projectID = field('直播项目 ID', '已获批的直播工具项目');
	const projectRoom = field('直播间号', '自己的完整数字房间号');
	const accessKey = temporary('Access Key ID', '直播开放平台开发密钥 ID');
	const accessSecret = temporary('Access Key Secret', '仅本场使用');
	const identity = temporary('主播身份码', '从 B 站互动应用中心获取');
	const allowProject = confirmBox('本项目已获许可，我已在本房间开播，并允许在自己的设备上显示本场弹幕。');
	const runProject = action('用身份码连接', 'lp-main', () => {
		const fields = {app_id:projectID.val(), room:projectRoom.val(), access_key:accessKey.val(),
			access_secret:accessSecret.val(), identity:identity.val(), approved:allowProject.input.checked};
		accessKey.input.value = accessSecret.input.value = identity.input.value = '';
		allowProject.input.checked = false;
		call('bili_project', fields);
	});
	const projectForm = box('lp-stack', [box('lp-grid', [projectID.node, projectRoom.node, accessKey.node,
		accessSecret.node, identity.node]), allowProject.node, box('lp-actions', [runProject]),
		txt('small','身份码用于已获批的直播工具项目。开启项目只接收本场弹幕，结束会话不会关闭直播间。')]);
	const website = button('网页授权','', () => method(false));
	const project = button('主播身份码','', () => method(true));
	let useProject = false;
	function method(flag) {
		useProject = flag;
		accessKey.input.value = accessSecret.input.value = identity.input.value = secret.input.value = '';
		approved.input.checked = allowProject.input.checked = false;
		project.setAttribute('aria-pressed', String(flag));
		website.setAttribute('aria-pressed', String(!flag));
		authForm.hidden = flag;
		projectForm.hidden = !flag;
	}
	const methods = box('lp-actions lp-methods', [website, project]);
	method(false);
	const endBili = action('结束 B 站会话', '', () => call('bili_stop'));
	section('bili', 'B 站', [
		txt('p', '先在 B 站开播。网站应用选「网页授权」，5 分钟内完成回调。获批直播工具选「主播身份码」。'),
		methods, authForm, projectForm, authNext, box('lp-actions', [endBili])
	]);

	const host = field('获批应用所在设备 IPv4', '本局域网地址');
	const dyRoom = field('授权房间号', '完整数字房间号');
	const dyOk = confirmBox('应用已获批，许可覆盖本场评论和局域网看板显示。');
	const receive = field('本机 HTTPS 接收地址');
	const dyKey = temporary('本场接入密钥', '仅本次显示');
	copyable(receive, '接收地址');
	copyable(dyKey, '接入密钥');
	const dyStart = action('允许本场接入', 'lp-main', () => call('dy_start',
		{peer:host.val(), room:dyRoom.val(), approved:dyOk.input.checked}, answer => {
			dyKey.input.value = answer.secret;
			dyOk.input.checked = false;
		}));
	const dyForm = box('lp-stack', [box('lp-grid', [host.node, dyRoom.node]), dyOk.node]);
	const dyDetails = box('lp-stack', [box('lp-grid', [receive.node, dyKey.node]),
		txt('small', '复制密钥给自己的获批应用，用后请清空剪贴板。2 分钟内发送首次心跳，之后每 10 秒一次。离开此页无法再次读取密钥。')]);
	const dyStop = action('停止接入', '', () => call('dy_stop'));
	section('douyin', '抖音', [
		txt('p', '接收已获批应用主动提交的文字。需要在该应用接入配套适配器，普通账号登录或填写房间号无法获取弹幕。'),
		dyForm, dyDetails, box('lp-actions', [dyStart, dyStop])
	]);

	const sender = field('编码器 IPv4', '指定一台同网段设备');
	const address = field('编码器的服务器地址');
	copyable(address, '编码器服务器地址');
	const destination = temporary('平台推流地址', '优先使用 rtmps://…');
	const streamKey = temporary('平台串流密钥', '地址已含密钥时留空');
	const plain = confirmBox('平台仅支持明文 RTMP，我已了解链路风险。');
	const own = confirmBox('我有权传播画面和声音，平台允许本场第三方推流。');
	const startVideo = action('等待编码器推流', 'lp-main', () => {
		const data = { peer:sender.val(), url:destination.val(), key:streamKey.val(),
			approved:own.input.checked, plain:plain.input.checked };
		destination.input.value = streamKey.input.value = '';
		call('video_start', data, () => { own.input.checked = plain.input.checked = false; });
	});
	const endVideo = action('停止转推', 'lp-stop', () => call('video_stop'));
	const counter = txt('span', '');
	section('video', '临时转推', [
		txt('p', '多平台、账号和常用推流请使用「直播管理」。此处仅供一次性单路转推，端口独立。请在可信局域网的编码器中填入以下服务器地址，串流名填 game。'),
		box('lp-grid', [sender.node, address.node, destination.node, streamKey.node]),
		txt('small', '编码器需直接推送到此地址，无法核实原始目的地址或经过改道的连接会被拒绝。推荐 H.264 与 AAC。目标仅在本场使用。'),
		plain.node, own.node, box('lp-actions', [startVideo, endVideo, counter]),
		txt('small', '等待连接最长 5 分钟，单场最长 4 小时。结束后请在目标平台确认关播。')
	]);
	const tabsNode = E('div', {class:'lp-tabs', role:'tablist', 'aria-label':'本场操作'}, Object.values(tabs));
	const tools = box('lp-card', [tabsNode, ...Object.values(panels)]);
	select(tab);

	function wipe() {
		for (const field of protectedInputs) field.value = '';
		for (const option of [pairConsent, approved, allowProject, dyOk, plain, own]) option.input.checked = false;
		link.removeAttribute('href');
		pin.textContent = '';
		mark.textContent = '';
		latest.textContent = '';
	}

	function update(data, host = {}) {
		status = data || {};
		const ok = !!status.ok;
		const s = status.states || {};
		banner.textContent = !ok ? '未启动' : status.demo ? '演示中' : '运行中';
		banner.className = 'lp-badge ' + (ok ? 'lp-on' : '');
		mode.textContent = !secure ? '请使用可信的 HTTPS 访问 LuCI，再操作本场会话。'
			: !write ? '当前账号只能查看运行状态。'
			: !ok ? errors.stopped
			: !status.host ? errors.network
			: status.demo ? '仅显示本地示例，5 分钟后自动结束。启用真实来源前请先结束演示。'
			: status.subnet + '  本场操作即时生效。修改底部配置并应用会结束会话。';
		for (const id in stats) {
			stats[id].textContent = ok ? labels[s[id]] || '未连接' : '—';
			stats[id].className = ['live', 'sending'].includes(s[id]) ? 'lp-active' : '';
		}
		for (const el of buttons) el.disabled = busy || !canAct || !ok;
		const states = {stopped:'未开播', waiting:'等待画面', streaming:'直播中', stalled:'画面中断', retry:'等待重试'};
		hostLabel.textContent = '主直播  ' + (states[host.state] || '状态不可用');
		current = host.state === 'streaming' && host.enabled === true && typeof host.session === 'string'
			? host.session : '';
		const active = status.demo || ['pending','connecting','live'].includes(s.bili)
			|| ['waiting','live'].includes(s.douyin);
		follow.disabled = follow.disabled || (!status.linked && (!current || !active
			|| ['waiting','starting','sending'].includes(s.video)));
		follow.textContent = status.linked ? '取消联动' : '随本场结束';
		hostNote.textContent = status.linked ? '已联动。主直播停止、中断或切换场次时，清空本场看板并撤销配对。'
			: status.link_ended ? '原场次已结束或状态不可用，已清空看板并撤销配对。'
			: current ? '接入消息源后，可选择在本场直播结束时自动清屏。'
			: '账号和多平台推流由直播管理负责。这里的操作只影响看板与临时转推。';
		startVideo.disabled = startVideo.disabled || !!status.linked;
		demo.textContent = status.demo ? '结束演示' : '开始演示';
		demo.disabled = demo.disabled || (!status.demo &&
			['pending','connecting','live'].includes(s.bili)) ||
			['waiting','live'].includes(s.douyin) || ['waiting','starting','sending'].includes(s.video);
		const port = location.port ? ':' + location.port : '';
		const base = status.host ? 'https://' + status.host + port : '';
		const origin = /^[a-z0-9.-]*[a-z][a-z0-9.-]*$/i.test(location.hostname) ? location.origin : base;
		displayURL.input.value = base ? origin + '/livepanel/' : '';
		receive.input.value = base ? base + '/cgi-bin/livepanel-feed' : '';
		paired.textContent = (status.pair === 'paired' ? '已配对 ' + status.viewer + '  剩余 ' + Math.ceil(status.remain / 60) + ' 分钟'
			: status.pair === 'pending' ? '待配对  剩余 ' + status.remain + ' 秒' : '未配对');
		if (status.pair !== 'pending') pin.textContent = '';
		if (s.bili !== 'pending') {
			link.removeAttribute('href');
			callback.input.value = '';
		}
		methods.hidden = ['pending','connecting','live'].includes(s.bili);
		authForm.hidden = methods.hidden || useProject;
		projectForm.hidden = methods.hidden || !useProject;
		authNext.hidden = s.bili !== 'pending';
		link.hidden = !link.hasAttribute('href');
		endBili.hidden = !methods.hidden;
		dyForm.hidden = dyStart.hidden = ['waiting','live'].includes(s.douyin);
		dyDetails.hidden = dyStop.hidden = !dyStart.hidden;
		if (!dyStart.hidden || s.douyin === 'live') dyKey.input.value = '';
		dyKey.node.hidden = !dyKey.input.value;
		address.input.value = status.host ? 'rtmp://' + status.host + ':11945/livepanel' : '';
		startVideo.hidden = ['waiting','starting','sending'].includes(s.video);
		endVideo.hidden = !startVideo.hidden;
		for (const el of [sender.input, destination.input, streamKey.input, plain.input, own.input])
			el.disabled = startVideo.hidden;
		counter.textContent = status.bytes_out ? '已转出 ' + (status.bytes_out / 1048576).toFixed(1) + ' MiB  ' + status.seconds + ' 秒' : '';
		if (!ok) wipe();
		const rows = status.rows || [];
		source.textContent = rows.length ? '最近 ' + rows.length + ' 条' : '';
		latest.textContent = '';
		for (const item of rows.slice(-5).reverse()) {
			const t = new Date(item.at * 1000).toTimeString().slice(0,5);
			latest.appendChild(box('lp-line', [txt('time', t), txt('span', names[item.source], 'lp-tag'),
				txt('span', item.text, 'lp-content')]));
		}
		if (!rows.length) latest.appendChild(txt('p', !ok ? '启动服务后可以在此预览。' :
			status.demo || s.bili === 'live' || s.douyin === 'live' ? '等待下一条弹幕…' :
			'点击「开始演示」体验看板，无需登录直播平台。', 'lp-placeholder'));
	}
	async function refresh() {
		if (busy || document.hidden) return;
		const id = ++serial;
		const [value, host] = await Promise.all([
			(canAct ? act('preview', '{}') : getStatus()).catch(() => ({})),
			(secure ? hostStatus() : Promise.resolve({})).catch(() => ({}))
		]);
		if (id === serial) update(value, host || {});
	}
	const page = box('lp-dashboard', [head, hostRow, mode, top, notice, preview, tools]);
	if (!canAct) {
		tools.hidden = preview.hidden = true;
		demo.hidden = stop.hidden = follow.hidden = true;
	}
	window.addEventListener('pagehide', wipe, {once:true});
	document.addEventListener('visibilitychange', () => {
		if (document.hidden) {
			++serial;
			latest.textContent = '';
		} else if (page.isConnected) refresh();
	});
	update({});
	poll.add(refresh, 2);
	refresh();
	return page;
}

return view.extend({
	load() { return uci.load('livepanel'); },
	render() {
		const m = new form.Map('livepanel', '看板设置',
			'首次使用请启用看板服务，保存并应用后开始演示。修改此处设置不会修改主直播配置。');
		const s = m.section(form.NamedSection, 'main', 'panel');
		s.addremove = false;
		let o = s.option(form.Flag, 'enabled', '启用看板服务',
			'服务启动后处于待命状态，需要手动发起每场会话。');
		o.rmempty = false;
		o = s.option(widgets.NetworkSelect, 'network', '可信局域网', '仅使用该网络的第一个可用私有 IPv4 子网。');
		o.nocreate = true;
		o.multiple = false;
		o.rmempty = false;
		o.filter = (id, name) => !['loopback','wan','wan6'].includes(name);
		o = s.option(form.ListValue, 'size', '看板初始字号');
		for (const n of [24,32,40,52,64]) o.value(String(n), n + ' px');
		o.rmempty = false;
		o = s.option(form.ListValue, 'retention', '弹幕显示时长', '仅在内存保留最多 30 条，停止来源时清除。');
		for (const n of [30,60,90,180]) o.value(String(n), n + ' 秒');
		o.rmempty = false;
		o = s.option(form.DynamicList, 'blocked', '屏蔽词', '每项不超过 32 个字符，最多 30 项。');
		o.datatype = 'maxlength(32)';
		o.validate = (_, value) => !Array.isArray(value) || value.length <= 30 || '最多添加 30 项';
		return m.render().then(node => box('lp-root', [
			E('link', {rel:'stylesheet',href:L.resource('livepanel/panel.css')}),
			dashboard(!m.readonly), node
		]));
	}
});
