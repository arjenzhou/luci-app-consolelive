'use strict';
'require view';
'require form';
'require tools.widgets as widgets';
'require rpc';
'require poll';
'require uci';
'require consolelive.setup as setup';
'require consolelive.studio as studio';

const hostStatus = rpc.declare({ object:'consolelive', method:'status', expect:{ '':{} } });
const getStatus = rpc.declare({ object:'livepanel', method:'status', expect:{ '':{} } });
const canAccess = rpc.declare({
	object:'session', method:'access', params:['scope','object','function'], expect:{ access:false }
});
const act = rpc.declare({
	object:'livepanel', method:'control', params:['action', 'input'], expect:{ '':{} }
});
const errors = {
	certificate:'未读到默认 HTTPS 证书。请在已验证的浏览器中核对证书 SHA-256 指纹的前 32 个字符，不一致时请勿输入配对码。',
	main_offline:'主直播已经结束或已切换，请确认当前场次后重试。',
	stopped:'看板服务未启动。请查看下方的看板设置。',
	changed:'设备申请或弹幕来源已变化。请在设备上重新申请并核对地址。',
	permission:'请核对本场许可和平台授权范围。',
	network:'所选网络暂时没有可用的私有 IPv4 地址，请核对网络设置。',
	peer:'请填写所选局域网内另一台设备的 IPv4 地址。',
	no_source:'请先试用示例弹幕，或在直播管理中接入本场弹幕。',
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
const names = { bili:'B 站', douyin:'抖音', ext:'直播管理', demo:'示例' };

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
		placeholder:placeholder || '', dir:'ltr', spellcheck:'false', autocomplete:type === 'password' ? 'new-password' : 'off' });
	input.id = 'lp-input-' + (++serialField);
	const caption = txt('label', label);
	caption.htmlFor = input.id;
	const node = E('div', { class:'lp-field' }, [caption, input]);
	return { input, node, val:() => input.value.trim() };
}
function confirmBox(content) {
	const input = E('input', { type:'checkbox', autocomplete:'off' });
	const caption = txt('span', content);
	return { input, caption, node:E('label', { class:'lp-check' }, [input, caption]) };
}
function disclosure(label, children, cls) {
	return E('details', {class:'lp-fold ' + (cls || '')}, [
		txt('summary', label), box('lp-stack', children)
	]);
}

function dashboard(write, enabled) {
	const secure = window.location.protocol === 'https:';
	const canAct = write && secure;
	const banner = txt('span', '正在连接', 'lp-badge');
	banner.setAttribute('role', 'status');
	const head = box('lp-head', [
		E('h2', {}, [setup.emblem(), setup.wordmark(), txt('span', '直播看板', 'lp-title')]),
		banner
	]);
	const title = txt('h3', '在手机或电视上看弹幕');
	const hint = txt('p', '');
	const mode = box('lp-intro', [title, hint]);
	const notice = E('div', {class:'lp-notice', role:'alert', tabindex:'-1'});
	const actions = [];
	const protectedInputs = [];
	let busy = false, status = {}, serial = 0, current = '';
	const manage = L.url('admin', 'services', 'consolelive', 'main');
	const chatPage = E('a', {class:'lp-url', href:manage + '#chat'}, '去设置弹幕');
	const watchPage = E('a', {class:'lp-url', href:manage + '#media'}, '设置局域网视频播放');
	const httpsPage = E('a', {class:'lp-url', href:'https://' + location.hostname +
		L.url('admin', 'services', 'consolelive', 'panel')}, '用 HTTPS 打开看板管理');

	function message(content) {
		notice.textContent = content;
		if (content) notice.focus?.();
	}
	function action(name, kind, fn) {
		const el = button(name, kind, fn);
		actions.push(el);
		return el;
	}
	function copyable(field, label) {
		const copy = button('复制', 'lp-copy', async () => {
			const value = field.input.value;
			if (!value) return;
			try {
				await navigator.clipboard.writeText(value);
				if (field.input.value !== value) return;
				copy.textContent = '已复制';
				window.setTimeout(() => { copy.textContent = '复制'; }, 1800);
			} catch (_) {
				if (field.input.value !== value) return;
				field.input.focus();
				field.input.select();
				notice.textContent = '请用系统的复制功能复制已选内容。';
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
		if (busy || !canAct || !status.ok) return;
		busy = true;
		const id = ++serial;
		actions.forEach(el => el.disabled = true);
		message('');
		try {
			const answer = await act(key, JSON.stringify(data || {}));
			if (id !== serial) return;
			if (!answer.ok) message(errors[answer.error] || '操作未完成，请检查服务状态。');
			else if (done) done(answer);
		} catch (_) {
			if (id === serial) message('无法访问看板服务，请检查当前连接和权限。');
		} finally {
			busy = false;
			await refresh();
		}
	}
	const demo = action('试用示例弹幕', 'lp-main', () => call('demo'));
	const endDemo = action('结束演示', '', () => call('demo_stop'));
	const start = box('lp-actions', [demo, chatPage, httpsPage]);
	const clear = action('清空弹幕', '', () => call('clear'));
	const latest = box('lp-scroll', []);
	const previewHeading = txt('h3', '最近弹幕');
	const preview = box('lp-preview', [box('lp-row', [previewHeading, endDemo, clear]), latest]);

	// Opening the public URL or requesting a connection never grants access.
	const displayURL = field('看板网址');
	copyable(displayURL, '看板网址');
	const qr = box('lp-qr', []);
	const manualHint = '用同一局域网内的手机或电视浏览器打开下方网址，点「申请连接」。';
	const addressHint = txt('p', manualHint);
	let qrURL = '';
	async function showAddress(url) {
		if (qrURL === url) return;
		qrURL = url;
		qr.replaceChildren();
		qr.hidden = true;
		addressHint.textContent = manualHint;
		if (!url) return;
		try {
			const result = await act('display_qr', JSON.stringify({url}));
			if (url !== qrURL || !result.ok) return;
			const canvas = studio.codeMatrix(result.qr);
			if (canvas) {
				canvas.setAttribute('aria-label', '扫码打开看板网址');
				qr.replaceChildren(canvas);
				qr.hidden = false;
				addressHint.textContent = '在同一局域网内，用手机扫码或在电视浏览器打开下方网址，点「申请连接」。';
			}
		} catch (_) { /* The address can always be opened manually. */ }
	}
	const viewer = field('设备上显示的 IP 地址', '填写手机或电视显示的地址');
	const pairConsent = confirmBox('');
	viewer.input.addEventListener('input', () => { pairConsent.input.checked = false; });
	const pin = txt('output', '', 'lp-pin');
	pin.setAttribute('dir', 'ltr');
	const paired = txt('h3', '');
	const expiry = txt('p', '');
	let pinRevision = '';
	function grant(peer, requested, revision) {
		if (!requested && !viewer.val()) {
			message('请填写显示设备上的 IP 地址。');
			viewer.input.focus?.();
			return;
		}
		if (!requested && !pairConsent.input.checked) {
			message('请先核对地址并确认允许这台设备查看。');
			pairConsent.input.focus?.();
			return;
		}
		return call('pair', {peer, requested, revision, approved:true}, data => {
			pinRevision = data.revision;
			pin.textContent = data.pin.slice(0, 4) + ' ' + data.pin.slice(4);
		});
	}
	const pairButton = action('生成配对码', 'lp-main', () => grant(viewer.val(), false, status.revision));
	const revoke = action('撤销配对', '', () => call('revoke', {revision:status.revision}));
	const mark = txt('output', '', 'lp-fingerprint');
	const gateway = txt('strong', '');
	const compare = action('显示证书指纹', '', () => {
		mark.textContent = '';
		call('tv_identity', {}, res => { mark.textContent = res.fingerprint || ''; });
	});
	const android = disclosure('我用的是 Android 电视客户端', [
		txt('p', '打开电视上的 ConsoleLive 看板，核对下方路由器地址，点「检查路由器」。'),
		gateway, box('lp-actions', [compare, mark]),
		txt('p', '核对两边的 8 组字符。完全一致后，在电视上申请连接。旧版可手动填写电视显示的 IP 地址。'),
		txt('small', '自定义证书需在可信浏览器中核对实际证书的 SHA-256 前 32 个字符。')
	]);
	const manual = disclosure('手动填写设备地址', [viewer.node, pairConsent.node, box('lp-actions', [pairButton])]);
	const requests = box('lp-requests', []);
	const requestNote = txt('p', '');
	const requestBox = box('lp-stack', [requestNote, requests]);
	const addresses = box('lp-address', [qr, box('lp-stack', [
		addressHint, displayURL.node
	])]);
	const pairForm = box('lp-pair', [
		txt('h3', '连接手机或电视'), requestBox, addresses, android, manual
	]);
	const result = box('lp-pair', [paired, pin, expiry, box('lp-actions', [revoke])]);
	const pairChanged = txt('p', '', 'lp-changed');
	pairChanged.setAttribute('role', 'status');
	let lastRequests = '';
	function showRequests(peers) {
		const key = [status.revision, ...peers].join('/');
		if (lastRequests === key) return;
		lastRequests = key;
		requestBox.hidden = !peers.length;
		const revision = status.revision;
		requests.replaceChildren(...peers.map(ip => {
			const allow = button('允许并生成配对码', 'lp-main', () => grant(ip, true, revision));
			allow.setAttribute('aria-label', '允许 ' + ip + ' 查看本场弹幕并生成配对码');
			return box('lp-request', [txt('strong', ip), allow]);
		}));
	}

	const follow = action('随本场直播结束', '', () => {
		if (status.linked) call('unlink');
		else if (current) call('follow', {session:current});
	});
	const hostNote = txt('span', '', 'lp-muted');
	const hostRow = box('lp-actions lp-follow', [follow, hostNote]);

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
		call('bili_login', args, answer => {
			secret.input.value = '';
			if (answer.login.startsWith('https://account.bilibili.com/')) link.href = answer.login;
			approved.input.checked = false;
		});
	});
	const finish = action('完成授权并连接', 'lp-main', () => {
		call('bili_finish', {callback:callback.val()}, () => { callback.input.value = ''; });
	});
	const authForm = box('lp-stack', [box('lp-grid', [client.node, secret.node, redirect.node, biliRoom.node]),
		disclosure('高级设置', [json.node]),
		approved.node, box('lp-actions', [begin])]);
	const loginHint = txt('p', '');
	const authNext = box('lp-stack', [loginHint, link, callback.node, box('lp-actions', [finish])]);
	const projectID = field('直播项目 ID', '已获批的直播工具项目');
	const projectRoom = field('直播间号', '自己的完整数字房间号');
	const accessKey = temporary('Access Key ID', '直播开放平台开发密钥 ID');
	const accessSecret = temporary('Access Key Secret', '仅本场使用');
	const identity = temporary('主播身份码', '从 B 站互动应用中心获取');
	const allowProject = confirmBox('本项目已获许可，我已在本房间开播，并允许在自己的设备上显示本场弹幕。');
	const runProject = action('用身份码连接', 'lp-main', () => {
		const fields = {app_id:projectID.val(), room:projectRoom.val(), access_key:accessKey.val(),
			access_secret:accessSecret.val(), identity:identity.val(), approved:allowProject.input.checked};
		call('bili_project', fields, () => {
			accessKey.input.value = accessSecret.input.value = identity.input.value = '';
			allowProject.input.checked = false;
		});
	});
	const projectForm = box('lp-stack', [box('lp-grid', [projectID.node, projectRoom.node, accessKey.node,
		accessSecret.node, identity.node]), allowProject.node, box('lp-actions', [runProject]),
		txt('small','身份码用于已获批的直播工具项目。开启项目只接收本场弹幕，结束会话不会关闭直播间。')]);
	const website = button('网页授权','', () => method(false));
	const project = button('主播身份码','', () => method(true));
	let useProject;
	function method(flag) {
		if (flag === useProject) return;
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
	const endBili = action('断开 B 站弹幕', '', () => call('bili_stop'));

	for (const el of [client.input, secret.input, redirect.input, biliRoom.input, json.input])
		el.addEventListener('input', () => { approved.input.checked = false; });
	for (const field of [projectID, projectRoom, accessKey, accessSecret, identity])
		field.input.addEventListener('input', () => { allowProject.input.checked = false; });
	const biliIntro = txt('p', '只在本场单独接入。先在 B 站开播，再选择获批的网站应用或直播工具。直播管理已有的弹幕会自动显示。');
	const biliState = txt('strong', '');
	const biliPanel = disclosure('用获批的 B 站应用接收弹幕', [
		biliState, biliIntro, methods, authForm, projectForm, authNext, box('lp-actions', [endBili])
	]);

	const host = field('获批应用所在设备 IPv4', '本局域网地址');
	const dyRoom = field('授权房间号', '完整数字房间号');
	const dyOk = confirmBox('应用已获批，许可覆盖本场评论和局域网看板显示。');
	for (const field of [host, dyRoom])
		field.input.addEventListener('input', () => { dyOk.input.checked = false; });
	const receive = field('本机 HTTPS 接收地址');
	const dyKey = temporary('本场接入密钥', '仅本次显示');
	copyable(receive, '接收地址');
	copyable(dyKey, '接入密钥');
	const dyStart = action('允许本场接入', 'lp-main', () => call('dy_start',
		{peer:host.val(), room:dyRoom.val(), approved:dyOk.input.checked}, answer => {
			dyKey.input.value = answer.secret;
			dyOk.input.checked = false;
		}));
	const dyForm = box('lp-stack', [
		txt('p', '仅接收自备的获批应用发来的抖音弹幕。需要发送应用，无法只用房间号或账号连接。'),
		box('lp-grid', [host.node, dyRoom.node]), dyOk.node, box('lp-actions', [dyStart])
	]);
	const dyHint = txt('small', '');
	const dyDetails = box('lp-stack', [box('lp-grid', [receive.node, dyKey.node]), dyHint]);
	const dyStop = action('停止接入', '', () => call('dy_stop'));

	const dyState = txt('strong', '');
	const dyPanel = disclosure('接收自备应用发送的抖音弹幕', [
		dyState, dyForm, dyDetails, box('lp-actions', [dyStop])
	]);

	const sender = field('推流电脑或编码器的 IP 地址', '指定一台同网段设备');
	const address = field('填写到推流软件的服务器地址');
	copyable(address, '编码器服务器地址');
	const destination = temporary('平台推流地址', '优先使用 rtmps://…');
	const streamKey = temporary('平台串流密钥', '地址已含密钥时留空');
	const plain = confirmBox('平台仅支持明文 RTMP，我已了解链路风险。');
	const own = confirmBox('我有权传播画面和声音，平台允许本场第三方推流。');
	function updateDestination() {
		own.input.checked = plain.input.checked = false;
		plain.node.hidden = !destination.val().startsWith('rtmp://');
	}
	for (const field of [sender, destination, streamKey])
		field.input.addEventListener('input', updateDestination);
	updateDestination();
	const startVideo = action('准备接收视频', 'lp-main', () => {
		const data = { peer:sender.val(), url:destination.val(), key:streamKey.val(),
			approved:own.input.checked, plain:plain.input.checked };
		call('video_start', data, () => {
			destination.input.value = streamKey.input.value = '';
			updateDestination();
		});
	});
	const endVideo = action('停止转推', 'lp-stop', () => call('video_stop'));
	const counter = txt('span', '');

	const videoForm = box('lp-stack', [
		txt('p', '把另一台设备发来的视频临时转推到一个平台。请用可信局域网，此操作不接入弹幕。'),
		sender.node, box('lp-grid', [destination.node, streamKey.node]),
		plain.node, own.node, box('lp-actions', [startVideo])
	]);
	const videoState = txt('strong', '');
	const videoNext = box('lp-stack', [
		address.node, txt('p', '在推流软件中填入上面的地址，串流密钥填 game。请在 5 分钟内开始直接推流。'),
		txt('small', '单场最长 4 小时。停止转推后请到目标平台确认关播。')
	]);
	const videoPanel = disclosure('临时转推视频', [
		videoState, videoForm, videoNext, box('lp-actions', [endVideo, counter])
	]);
	const stop = action('全部停止', 'lp-stop', () => call('stop', {}, wipe));
	const stopNote = txt('small', '直播管理提供的弹幕会自动恢复。要停止同步，请到直播管理关闭对应来源。');
	const stopAll = box('lp-actions', [stop, stopNote]);
	const tools = disclosure('更多工具', [biliPanel, dyPanel, videoPanel, stopAll, watchPage], 'lp-tools');
	const task = box('lp-task', [mode, start]);

	function wipe() {
		for (const field of protectedInputs) field.value = '';
		updateDestination();
		for (const option of [pairConsent, approved, allowProject, dyOk, plain, own]) option.input.checked = false;
		link.removeAttribute('href');
		pin.textContent = mark.textContent = latest.textContent = viewer.input.value = '';
		paired.textContent = expiry.textContent = gateway.textContent = displayURL.input.value = '';
		receive.input.value = address.input.value = '';
		pinRevision = '';
		showAddress('');
		showRequests([]);
	}

	function updatePair(previous, ready) {
		const pending = status.pair === 'pending';
		const granted = pending || status.pair === 'paired';
		const changed = previous.revision !== status.revision || previous.host !== status.host;
		if (changed || !ready || granted) {
			pairConsent.input.checked = false;
			mark.textContent = viewer.input.value = '';
		}
		if (!pending || pinRevision !== status.revision) pin.textContent = '';
		if (granted || !ready || status.requests?.length) pairChanged.textContent = '';
		else if (previous.pair === 'paired' || previous.pair === 'pending')
			pairChanged.textContent = '上次配对已失效。请在显示设备上重新申请连接。';
		pairChanged.hidden = !pairChanged.textContent;
		pairForm.hidden = !ready || granted;
		result.hidden = !ready || !granted;
		requestNote.textContent = status.demo ? '核对设备上的地址。仅允许这台设备查看示例弹幕，演示结束后自动断开。'
			: '请核对设备上的地址。仅允许自己的设备查看本场弹幕，最多 2 小时。';
		pairConsent.caption.textContent = status.demo ? '我已核对地址，只允许这台设备查看本次演示。'
			: '我已核对地址，只允许这台设备查看本场弹幕。';
		const port = location.port ? ':' + location.port : '';
		const base = status.host ? 'https://' + status.host + port : '';
		const origin = location.hostname !== 'localhost' && /^[a-z0-9.-]*[a-z][a-z0-9.-]*$/i.test(location.hostname)
			? location.origin : base;
		const url = !pairForm.hidden ? origin + '/livepanel/' : '';
		if (displayURL.input.value !== url) displayURL.input.value = url;
		gateway.textContent = (status.host || '') + port;
		showAddress(url);
		showRequests(pairForm.hidden ? [] : status.requests || []);
		if (!granted || !ready) paired.textContent = expiry.textContent = '';
		else {
			revoke.textContent = pending ? '取消配对码' : '断开设备';
			const minutes = Math.ceil(status.remain / 60);
			paired.textContent = pending ? '在 ' + status.viewer + ' 上输入配对码' : '已连接 ' + status.viewer;
			expiry.textContent = pending ? (pin.textContent ? '配对码还可用 ' + status.remain + ' 秒。'
				: '此页无法再次查看配对码。请取消配对码后重新生成。')
				: status.demo ? '演示结束后会自动断开。查看真实弹幕时需重新配对。'
				: '仅可查看本场弹幕，剩余 ' + minutes + ' 分钟。新增来源后需重新连接。';
		}
		receive.input.value = base ? base + '/cgi-bin/livepanel-feed' : '';
		address.input.value = base ? 'rtmp://' + status.host + ':11945/livepanel' : '';
	}

	function updateTools(previous, available) {
		const s = status.states || {};
		const activeBili = ['pending','connecting','live'].includes(s.bili);
		const activeApp = ['waiting','live'].includes(s.douyin);
		const sending = ['waiting','starting','sending'].includes(s.video);
		const chat = activeBili || activeApp || s.ext === 'live';
		tools.hidden = !available || !!status.demo;
		const before = previous.states || {};
		for (const [id, group, state] of [['bili', biliPanel, biliState], ['douyin', dyPanel, dyState],
			['video', videoPanel, videoState]]) {
			const show = s[id] && !['off', 'ended'].includes(s[id]);
			state.hidden = !show;
			state.textContent = show ? labels[s[id]] || '连接失败，请检查配置后重试。' : '';
			if (show && before[id] !== s[id]) tools.open = group.open = true;
		}
		if (s.bili !== 'pending') {
			link.removeAttribute('href');
			callback.input.value = '';
		}
		methods.hidden = biliIntro.hidden = activeBili;
		authForm.hidden = activeBili || useProject;
		projectForm.hidden = activeBili || !useProject;
		authNext.hidden = s.bili !== 'pending';
		link.hidden = !link.hasAttribute('href');
		loginHint.textContent = link.hidden ? '粘贴刚才授权后的地址。需要新链接时，请先取消授权。'
			: '在 B 站完成授权，5 分钟内将跳转后的完整网址粘贴到这里。';
		endBili.hidden = !activeBili;
		endBili.textContent = s.bili === 'pending' ? '取消授权请求' : '断开 B 站弹幕';
		dyForm.hidden = activeApp;
		dyDetails.hidden = dyStop.hidden = !activeApp;
		if (s.douyin !== 'waiting') dyKey.input.value = '';
		dyKey.node.hidden = !dyKey.input.value;
		dyHint.textContent = s.douyin === 'live' ? '正在接收应用发送的弹幕。'
			: dyKey.input.value ? '将密钥复制到获批应用，用后清空剪贴板。2 分钟内发送首次心跳，之后每 10 秒一次。'
			: '密钥只显示一次。需要新密钥时，请停止接入后重新申请。';
		videoForm.hidden = sending || !!status.linked;
		videoNext.hidden = s.video !== 'waiting';
		endVideo.hidden = !sending;
		if (status.linked) {
			videoState.hidden = false;
			videoState.textContent = '要临时转推视频，请先取消随直播结束的设置。';
		}
		counter.textContent = status.bytes_out ? '已转出 ' + (status.bytes_out / 1048576).toFixed(1) + ' MiB  ' + status.seconds + ' 秒' : '';
		stopAll.hidden = !(s.ext === 'live' || (chat && sending) || (activeBili && activeApp));
		stop.textContent = sending ? '清空看板并停止临时转推' : activeBili || activeApp
			? '断开所有看板来源和设备' : '清屏并断开设备';
		stopNote.hidden = s.ext !== 'live';
		hostRow.hidden = !available || (!status.linked && !status.link_ended &&
			(!current || !(activeBili || activeApp) || sending));
		follow.hidden = !status.linked && (!current || !chat || sending);
		follow.textContent = status.linked ? '取消自动结束' : '随本场直播结束';
		hostNote.textContent = status.linked ? '直播中断或切换时，将自动清屏并断开设备。'
			: status.link_ended ? '原场次已结束或中断，已清屏并断开设备。'
			: '本场直播结束时，可自动清屏并断开设备。';
		return sending;
	}

	function update(data, host = {}) {
		const previous = status;
		status = data || {};
		const s = status.states || {};
		const ok = !!status.ok;
		const available = canAct && ok && !!status.host;
		const live = [s.ext, s.bili, s.douyin].includes('live');
		const ready = available && (status.demo || live || status.pair === 'paired' || status.pair === 'pending');
		const connecting = s.bili === 'connecting' || s.douyin === 'waiting';
		const pending = s.bili === 'pending';
		const running = status.demo || live || connecting || pending;
		current = host.state === 'streaming' && host.enabled === true && typeof host.session === 'string'
			? host.session : '';
		for (const el of actions) el.disabled = busy || !available;
		if (!ok || (previous.host && previous.host !== status.host)) wipe();
		const sending = updateTools(previous, available);
		const summary = !ok ? (write && status.error === 'stopped' && !enabled ? '未启用' : '服务不可用')
			: !status.host ? '网络不可用' : status.demo ? '演示中' : live ? '弹幕已接入'
			: connecting ? '正在连接' : pending ? '等待授权' : '等待弹幕';
		if (banner.textContent !== summary) banner.textContent = summary;
		banner.className = 'lp-badge ' + (ok && live ? 'lp-on' : ok && status.host ? 'lp-wait' : '');
		mode.hidden = !!ready;
		title.textContent = '在手机或电视上看弹幕';
		hint.textContent = '直播管理接入的弹幕会自动显示。还没开播也能试用 5 分钟。';
		if (!secure) hint.textContent = '配对需要可信的 HTTPS 连接。请核对路由器证书。';
		else if (!write) hint.textContent = (sending ? '临时视频转推' + labels[s.video] + '。' : '') +
			'当前账号只能查看状态。配对设备需要管理员权限。';
		else if (!ok && status.error === 'stopped' && !enabled)
			hint.textContent = '打开「启用直播看板」，点「保存并应用」。无需开播就能试用。';
		else if (!ok) hint.textContent = '暂时连不上看板服务。请检查看板设置，页面会自动重试。';
		else if (!status.host) hint.textContent = errors.network;
		else if (pending) hint.textContent = '请在下方完成 B 站授权。连接后即可配对设备。';
		else if (connecting) hint.textContent = s.douyin === 'waiting'
			? '正在等待获批应用发送数据。收到后即可配对设备。' : '正在连接 B 站，连接后即可配对设备。';
		else if (sending) hint.textContent = '临时转推只发送视频。要在副屏看弹幕，请先设置弹幕来源。';
		else if (host.chat === 'ready') hint.textContent = '正在等待直播管理同步弹幕，连接后即可配对设备。';
		else if (host.chat === 'waiting') hint.textContent = host.state === 'streaming'
			? '还没有接入弹幕。可以检查弹幕来源，或先用示例试一下。'
			: '开播后会自动接收已设置的弹幕。现在可以先试用 5 分钟。';
		demo.hidden = !available || !!running || sending || host.chat === 'ready';
		endDemo.hidden = !available || !status.demo;
		demo.disabled = demo.disabled || demo.hidden;
		chatPage.hidden = !available || !!running || host.chat === 'ready';
		httpsPage.hidden = secure;
		start.hidden = demo.hidden && chatPage.hidden && httpsPage.hidden;
		task.hidden = mode.hidden && start.hidden;
		updatePair(previous, ready);
		const rows = (status.rows || []).slice(status.demo ? -1 : -5);
		preview.hidden = !ready;
		clear.hidden = !!status.demo || !rows.length;
		previewHeading.textContent = status.demo ? '示例弹幕' +
			(status.demo_seconds != null ? '（剩余 ' + Math.ceil(status.demo_seconds / 60) + ' 分钟）' : '')
			: '最近弹幕';
		latest.textContent = '';
		if (ready) {
			for (const item of rows.reverse()) {
				const t = new Date(item.at * 1000).toTimeString().slice(0,5);
				const line = [txt('time', t)];
				if (!status.demo) line.push(txt('span', names[item.source], 'lp-tag'));
				line.push(txt('span', item.text, 'lp-content'));
				latest.appendChild(box('lp-line', line));
			}
			if (!rows.length) latest.appendChild(txt('p', '等待下一条弹幕…', 'lp-placeholder'));
		}
	}

	async function refresh() {
		if (busy || document.hidden) return;
		const id = ++serial;
		const [value, host] = await Promise.all([
			(canAct ? act('preview', '{}') : getStatus()).catch(() => ({})),
			(canAct ? hostStatus() : Promise.resolve({})).catch(() => ({}))
		]);
		if (id === serial && !document.hidden) update(value, host || {});
	}
	const page = box('lp-dashboard', [head, task, notice, result, preview, pairChanged, pairForm, hostRow, tools]);
	for (const node of [task, preview, result, pairForm, pairChanged, hostRow, tools]) node.hidden = true;
	window.addEventListener('pagehide', () => { ++serial; wipe(); });
	document.addEventListener('visibilitychange', () => {
		if (document.hidden) {
			latest.textContent = '';
		} else if (page.isConnected) refresh();
	});
	poll.add(refresh, 2);
	refresh();
	return page;
}

return view.extend({
	async load() {
		if (location.protocol !== 'https:') return false;
		const read = await canAccess('uci', 'livepanel', 'read').catch(() => false);
		if (read !== true) return false;
		return uci.load('livepanel').then(() => !!uci.get('livepanel', 'main')).catch(() => false);
	},

	addFooter() {
		// Keep the native LuCI save, rollback and validation behaviour, but
		// only show the settings actions alongside the form they affect.
		const footer = setup.formActions(this.super('addFooter', []));
		const settings = document.querySelector('.lp-settings');
		if (settings) {
			const actions = footer.querySelector('.cbi-page-actions');
			if (actions) settings.appendChild(actions);
		}
		return footer;
	},

	async render(settings) {
		const enabled = settings && uci.get('livepanel', 'main', 'enabled') === '1';
		const assemble = (write, node) => box('lp-root', [
			E('link', {rel:'stylesheet',href:L.resource('consolelive/consolelive.css')}),
			E('link', {rel:'stylesheet',href:L.resource('livepanel/panel.css')}),
			dashboard(write, enabled), node
		]);
		const readonly = () => {
			this.handleSave = this.handleSaveApply = this.handleReset = null;
			return assemble(false, E('div'));
		};
		if (!settings || !await canAccess('ubus', 'livepanel', 'control').catch(() => false)) return readonly();
		const m = new form.Map('livepanel');
		const s = m.section(form.NamedSection, 'main', 'panel');
		s.addremove = false;
		let o = s.option(form.Flag, 'enabled', '启用直播看板');
		o.rmempty = false;
		o = s.option(widgets.NetworkSelect, 'network', '允许连接的局域网', '只能连接同一局域网内经你确认的设备。');
		o.nocreate = true;
		o.multiple = false;
		o.rmempty = false;
		o.keepunknown = true;
		o.filter = (id, name) => !['loopback','wan','wan6'].includes(name);
		o.depends('enabled', '1');
		o.retain = true;
		o = s.option(form.ListValue, 'size', '初始字号');
		for (const n of [24,32,40,52,64]) o.value(String(n), n + ' px');
		o.rmempty = false;
		o = s.option(form.ListValue, 'retention', '弹幕显示时长', '最多显示 30 条，停止来源时清空。');
		for (const n of [30,60,90,180]) o.value(String(n), n + ' 秒');
		o.rmempty = false;
		o = s.option(form.DynamicList, 'blocked', '屏蔽词', '每项不超过 32 个字符，最多 30 项。');
		o.datatype = 'maxlength(32)';
		o.validate = (_, value) => !Array.isArray(value) || value.length <= 30 || '最多添加 30 项';
		const render = s.renderOptions.bind(s);
		s.renderOptions = async function(...args) {
			const nodes = await render(...args);
			nodes.querySelector('[data-name="enabled"]')?.classList.add('cl-flag');
			const network = nodes.querySelector('[data-name="network"]');
			if (network) nodes.appendChild(box('cl-fields', [network]));
			const fields = Array.from(nodes.children).filter(n => ['size','retention','blocked'].includes(n.dataset.name));
			const display = disclosure('字号、显示时长和屏蔽词', fields, 'lp-display cl-fields');
			display.addEventListener('validation-failure', () => { display.open = true; });
			nodes.appendChild(display);
			return nodes;
		};
		const node = await m.render();
		if (m.readonly) return readonly();
		const content = enabled
			? [txt('p', '应用更改将断开显示设备，并停止本场看板和临时转推。'), node] : [node];
		const section = disclosure('看板设置', content, 'lp-settings cl-page');
		section.open = !enabled;
		section.addEventListener('validation-failure', () => { section.open = true; });
		return assemble(true, section);
	}
});
