'use strict';
'require baseclass';
'require form';
'require rpc';
'require uci';
'require ui';
'require consolelive.setup as setup';
'require consolelive.studio as studio';

const { button, text } = studio;
const invoke = rpc.declare({
	object: 'consolelive', method: 'account', params: ['action', 'profile', 'revision', 'value'],
	expect: { '': {} }
});
const issues = {
	unavailable: '账号服务尚未就绪，请确认已保存并应用，稍后重试。',
	missing: '账号管理组件不可用，请检查安装。',
	config: '请检查应用凭据或回调地址。',
	permission: '未授予读取账号资料的权限，请核对应用权限后重新授权。',
	device_offline: '未找到在线设备。请在手机打开获批的应用并保持前台运行。',
	broker_version: '设备或配套服务不支持单独登录，请更新两端。',
	owned: '正在使用此账号开播或关播，请先在直播管理中核实场次。',
	oauth: '未获得有效授权，请检查应用设置和权限后重试。'
};
const names = { bili: 'B 站', douyin: '抖音设备', douyin_web: '抖音网站' };
const keys = {
	douyin_web: ['dy_client', 'dy_secret', 'dy_redirect', 'dy_broker', 'dy_broker_key']
};

function reason(data) {
	if (!issues[data.error]) return studio.humanError(data);
	return issues[data.error] + (Number.isInteger(data.code) ? '（错误码 ' + data.code + '）' : '');
}

async function call(action, row = {}, value = '') {
	const response = await invoke(action, row.profile || '', row.revision || '', value);
	if (!response.ok) throw { userMessage: reason(response) };
	return response;
}

function external(label, url) {
	return text('a', label, {
		href: url, target: '_blank', rel: 'noopener noreferrer', referrerpolicy: 'no-referrer'
	});
}

function settings(view, section) {
	const fields = {};
	// Website identity has no role in a broadcast. Keep existing (including
	// incomplete) settings editable so owners can still clear their grant.
	if (!keys.douyin_web.some(key => uci.get('consolelive', 'main', key))) return fields;
	function field(type, key, label, hint) {
		const option = section.taboption('accounts', type, key, label, hint);
		fields[key] = option;
		return option;
	}
	field(form.Value, 'dy_client', '抖音 Client Key', '使用已开通网站扫码登录和 user_info 权限的应用。');
	field(form.Value, 'dy_secret', '抖音 Client Secret', '以明文保存在路由器配置中。').password = true;
	field(form.Value, 'dy_redirect', '网站回调地址', '填写已登记的 HTTPS 完整地址。配套服务使用 /douyin/oauth。')
		.validate = (_, v) => !v || /^https:\/\/[^\s/?#@]+\/[^\s?#]*$/.test(v) || '请填写不带查询参数的 HTTPS 回调路径';
	field(form.Value, 'dy_broker', '回调服务根地址（可选）', '留空时手动粘贴回调网址。配套服务可自动完成授权。')
		.validate = (_, v) => !v || /^https:\/\/[^\s/?#@]+(?:\/[^\s?#]*)?$/.test(v) || '请填写 HTTPS 服务根地址';
	const key = field(form.Value, 'dy_broker_key', '回调服务路由器密钥（可选）', '使用配套服务时填写 ROUTER_KEY。');
	key.password = true;
	key.validate = (_, v) => !v || /^[a-zA-Z0-9._~-]{32,256}$/.test(v) || '请检查密钥，至少需要 32 个字符';
	for (const name of ['dy_client', 'dy_secret'])
		fields[name].validate = (_, v) => !v || /^[!-~]+$/.test(v) || '应用凭据不能包含空格或中文';

	// Check optional website settings before LuCI mutates its in-memory UCI data, even
	// if the fields are collapsed or the user is on a different tab.
	function check() {
		const has = name => fields[name].formvalue('main');
		const required = {
			douyin_web: keys.douyin_web.slice(3).some(has) ? keys.douyin_web : keys.douyin_web.slice(0, 3)
		};
		for (const [kind, names] of Object.entries(required)) {
			const needed = names.some(has);
			if (!needed) continue;
			const missing = names.find(name => !has(name));
			const bad = missing || keys[kind].find(name => fields[name].isActive('main') && !fields[name].isValid('main'));
			if (!bad) continue;
			const field = fields[bad];
			select('accounts', kind);
			const input = document.getElementById(field.cbid('main'));
			input?.focus();
			const note = missing ? '请填写' + field.title + '，或清空这组设置。' :
				'请检查' + field.title + '。' + (field.getValidationError('main') || '');
			ui.addNotification(null, text('p', note), 'error');
			return false;
		}
		return true;
	}
	for (const name of ['handleSave', 'handleSaveApply']) {
		if (typeof view[name] !== 'function') continue;
		const run = view[name].bind(view);
		view[name] = (...args) => check() ? run(...args) : Promise.resolve();
	}
	return fields;
}

function select(tab, kind) {
	const link = document.querySelector('.cl-page .cbi-tabmenu [data-tab="' + tab + '"] a');
	if (!link) return;
	link.click();
	const panel = kind && document.getElementById('cl-settings-' + kind);
	const provider = kind && document.querySelector('.cl-accounts [data-provider="' + kind + '"]');
	if (panel) {
		if (panel.hidden) document.querySelector('[aria-controls="' + panel.id + '"]')?.click();
		panel.scrollIntoView({ block: 'nearest' });
	} else if (provider) {
		provider.scrollIntoView({ block: 'nearest' });
		(provider.querySelector('[data-login="login"]:enabled, .cl-account-actions button:enabled') ||
			provider.querySelector('.cl-account-edit') || link).focus({ preventScroll: true });
	} else link.focus();
}

function status(row) {
	if (row.locked) return '场次使用中';
	if (row.state === 'staged') return '等待应用设置';
	if (row.state === 'pending') return row.kind === 'douyin' ? '等待手机确认' : '等待授权';
	if (row.state === 'invalid' || row.state === 'incomplete') return '待检查';
	if (row.state === 'checking') return '正在核对';
	if (row.state === 'authorizing' || row.state === 'finishing') return '正在完成授权';
	if (row.state === 'cancelling') return '正在取消';
	if (row.state === 'network') return '连接失败';
	if (row.state === 'saved') return '待验证';
	if (row.error === 'oauth' || row.error === 'changed') return '授权待核对';
	if (row.kind === 'douyin') return row.confirmed_at ? (row.device_age < 30 ? '已确认登录' : '曾确认登录') : '未确认登录';
	if (row.authorized) return '已授权';
	if (row.expires) return '授权已过期';
	return '未授权';
}

function information(row) {
	const hints = [];
	if (row.nickname) hints.push('昵称 ' + row.nickname);
	if (row.room) hints.push('房间 ' + row.room, row.room_title, { live: '直播中', offline: '未开播' }[row.platform]);
	if (row.authorized && row.expires) hints.push('有效期至 ' + new Date(row.expires * 1000).toLocaleString());
	if (row.confirmed_at) hints.push('上次确认 ' + new Date(row.confirmed_at * 1000).toLocaleString());
	if (row.device_age != null) hints.push(row.device_age < 30 ? '手机在线' : '手机上次联系超过 30 秒');
	return hints.filter(Boolean).join('  ');
}

function safeLink(raw, kind) {
	const url = new URL(raw);
	const hosts = { bili: ['account.bilibili.com'], douyin_web: ['open.douyin.com'] };
	if (url.protocol !== 'https:' || url.username || url.password || url.port || !hosts[kind]?.includes(url.hostname))
		throw { userMessage: '无法核实授权网址，请重新发起登录。' };
	return url.href;
}

async function dialog(row, update) {
	const result = await call('show', row);
	const device = row.kind === 'douyin';
	const timer = E('p', { class: 'cl-login-time' });
	const error = E('p', { class: 'cl-login-error', role: 'alert' });
	const end = Date.now() + result.seconds * 1000;
	let input, anchor, interval;
	const close = () => {
		if (input) input.value = '';
		if (anchor) anchor.removeAttribute('href');
		window.clearInterval(interval);
		if (timer.isConnected) {
			ui.hideModal();
			timer.closest('.cl-login-modal')?.replaceChildren();
		}
	};
	const send = async (action) => {
		try {
			await call(action, row, action === 'submit' ? input.value.trim() : '');
			close();
			await update();
		} catch (e) {
			error.textContent = e.userMessage || '请求失败，请重试。';
		}
	};
	const content = [];
	if (device) {
		content.push(text('p', '请打开已连接的手机应用，在「登录请求」中核对配置名称并确认。此次操作只确认登录，不申请推流地址。'));
	} else {
		const url = safeLink(result.link, row.kind);
		const open = safeLink(result.desktop || url, row.kind);
		const qr = row.kind !== 'douyin_web' && studio.codeMatrix(result.qr);
		const hint = row.kind === 'bili'
			? '用手机浏览器扫码，或在新窗口中登录 B 站。此处只授权账号，开播时还需单独确认。'
			: '打开抖音官方授权页，用抖音 App 扫描页面上的二维码。仅申请读取公开资料的权限。';
		content.push(text('p', hint));
		if (qr) content.push(E('div', { class: 'cl-login-qr' }, [qr]));
		anchor = external(row.kind === 'bili' ? '打开 B 站授权页' : '打开抖音扫码登录页', open);
		content.push(E('p', {}, [anchor]));
		input = studio.secureField('完整回调网址', '粘贴含 code 和 state 的完整回调网址');
		const submit = button('提交回调', () => send('submit'), 'cbi-button-action');
		const manual = E('div', { class: 'cl-login-manual' }, [
			text('p', '请从已登记的应用复制授权后收到的完整回调网址。不要分享这个网址。'), input, submit
		]);
		if (result.automatic) content.push(text('p', '正在等待回调服务自动返回。'),
			E('details', {}, [text('summary', '手动提交回调'), manual]));
		else content.push(manual);
	}
	content.push(timer, error, E('div', { class: 'button-row' }, [
		button('稍后继续', close), button('取消本次授权', () => send('cancel'))
	]));
	ui.showModal(row.kind === 'bili' ? '授权哔哩哔哩主播账号' : names[row.kind] + (device ? '登录确认' : '登录授权'), content, 'cl-target-modal', 'cl-login-modal');
	const tick = () => {
		const left = Math.ceil((end - Date.now()) / 1000);
		if (!timer.isConnected || left <= 0) return close();
		timer.textContent = '本次请求还剩 ' + left + ' 秒';
	};
	interval = window.setInterval(tick, 1000);
	tick();
	return rows => {
		if (!rows.some(r => r.profile === row.profile && r.state === 'pending' && r.revision === row.revision))
			close();
		return timer.isConnected;
	};
}

function manager(section, fields, onChange) {
	let root, panels, tip, message, activeModal, want, last, checking = false;
	let staged = false, updates = 0;
	const writable = () => !section.map.readonly;
	const profiles = studio.profiles(section, changed);
	function modified(kind) {
		return keys[kind]?.some(key => {
			const field = fields[key];
			if (!field) return false;
			const value = field.formvalue('main') || '';
			return value !== (field.cfgvalue('main') || field.default || '');
		}) || false;
	}
	function instructions() {
		const changed = staged || Object.keys(keys).some(modified);
		tip.textContent = changed ? '接入设置有改动。请先「保存并应用」，再完成授权。'
			: '只在局域网观看，或已有平台推流地址？直接到「视频转推」设置即可。';
		for (const panel of Object.values(panels)) {
			const dirty = staged || modified(panel.kind);
			for (const btn of panel.list.querySelectorAll('[data-login]')) btn.disabled = dirty;
		}
	}
	async function changed() {
		onChange?.();
		const changes = await uci.changes().catch(() => ({}));
		staged = !!changes.consolelive?.length;
		last = '';
		await refresh();
	}
	async function act(action, row) {
		if (staged || modified(row.kind)) throw { userMessage: '请先保存并应用账号设置。' };
		if (action === 'show') {
			activeModal = await dialog(row, refresh);
			return;
		}
		if (action === 'forget') {
			const hint = row.kind === 'douyin' ? '清除本机的登录确认记录？手机上的账号将保持登录。'
				: '清除路由器上的账号授权？相关功能将停止使用这个账号。平台端的授权可在平台管理。';
			if (!window.confirm(hint)) return;
		}
		await call(action, row);
		if (action === 'login') want = { profile: row.profile, until: Date.now() + 20000 };
		await refresh();
	}
	function item(row) {
		const id = row.profile.startsWith('target:') && row.profile.slice(7);
		const actions = [];
		const action = (label, name, primary) => {
			const control = button(label, () => act(name, row), primary ? 'cl-primary' : '');
			control.dataset.login = name;
			actions.push(control);
		};
		const busy = ['checking', 'finishing', 'cancelling', 'authorizing'].includes(row.state);
		if (!row.locked && writable() && row.revision && !busy) {
			if (row.state === 'pending') {
				action(row.kind === 'douyin' ? '查看请求' : '继续授权', 'show', true);
				action('取消授权', 'cancel');
			} else if (row.state !== 'incomplete') {
				if (row.kind === 'douyin') {
					action('请手机确认登录', 'login', true);
					action('检查设备', 'inspect');
					if (row.confirmed_at) action('清除记录', 'forget');
				} else {
					if (!row.authorized) action(row.kind === 'bili' ? '授权主播账号' : '扫码核对昵称', 'login', true);
					if (row.authorized || row.expires) {
						action(row.kind === 'bili' ? '读取房间' : '重新核对昵称', 'inspect', true);
						action('清除授权', 'forget');
					}
				}
			}
		}
		if (id && !row.locked && writable() && !busy && row.state !== 'pending') {
			actions.push(button(row.kind === 'bili' ? '编辑应用' : '设置', () => profiles.edit(row.kind, id)),
				button('移除', () => profiles.remove(id)));
		}
		const state = text('span', status(row), { class: 'cl-account-state',
			'data-ok': String(!row.error && !!(row.authorized || (row.confirmed_at && row.device_age < 30))) });
		const note = row.locked ? issues.owned : row.error ? reason(row) : row.state === 'incomplete' ? issues.config :
			row.state === 'network' ? '无法连接平台，请稍后重试。' : '';
		return E('div', { class: 'cl-account-row', 'data-profile': row.profile }, [
			E('div', { class: 'cl-account-data' }, [
				E('div', {}, id ? [text('strong', row.label || id), state] : [state]),
				text('div', information(row)), text('div', note, { class: 'cl-account-error' })
			]), E('div', { class: 'cl-account-actions' }, actions)
		]);
	}

	function configured() {
		const rows = uci.sections('consolelive', 'target')
			.filter(t => ['bili', 'douyin'].includes(t.kind))
			.map(t => ({ profile: 'target:' + t['.name'], label: t.label || t['.name'], kind: t.kind }));
		if (uci.get('consolelive', 'main', 'dy_client')) rows.push({ profile: 'douyin_web', kind: 'douyin_web' });
		return rows;
	}
	async function refresh() {
		if (!root?.isConnected || !root.closest('[data-tab-active="true"]') || checking || !writable()) return;
		const node = root;
		checking = true;
		try {
			const expected = configured();
			const data = expected.length || activeModal ? await call('list') : { accounts: [] };
			if (node !== root) return;
			const rows = expected.map(entry => {
				if (staged) return { ...entry, state: 'staged' };
				const match = data.accounts?.find(row => row.profile === entry.profile && row.kind === entry.kind);
				return match ? { ...match, ...entry } : { ...entry, state: 'invalid', error: 'unavailable' };
			});
			message.textContent = '';
			// Keep keyboard focus, typed inputs and open configuration panels
			// across polls. The dialog owns its own expiry countdown.
			const signature = JSON.stringify(rows, (key, value) => key === 'seconds' ? undefined :
				key === 'device_age' ? value < 30 : value);
			if (signature !== last) {
				for (const panel of Object.values(panels)) {
					const items = rows.filter(row => row.kind === panel.kind);
					panel.list.replaceChildren(...items.map(item));
					panel.list.hidden = !items.length;
					if (panel.kind === 'douyin') panel.node.hidden = !items.length;
				}
				last = signature;
				instructions();
			}
			if (activeModal && !activeModal(rows)) activeModal = null;
			if (want && Date.now() > want.until) want = null;
			if (want && !activeModal) {
				const pending = rows.find(row => row.profile === want.profile && row.state === 'pending');
				if (pending && !document.body.classList.contains('modal-overlay-active')) {
					want = null;
					await act('show', pending);
				}
			}
		} catch (e) {
			message.textContent = e.userMessage || '无法读取账号状态，请检查管理员权限。';
		} finally {
			checking = false;
		}
	}

	function render(take) {
		const first = ++updates;
		last = '';
		panels = {};
		message = E('div', { role: 'alert', class: 'cl-account-error' });
		tip = E('span');
		function group(kind, icon, label, hint, title, url, more) {
			const list = E('div', { class: 'cl-account-list', hidden: 'hidden', 'aria-live': 'polite' });
			panels[kind] = { list, kind };
			const fields = keys[kind] && E('div', { class: 'cl-fields cl-account-fields', hidden: 'hidden',
				id: 'cl-settings-' + kind }, [
				...take(...keys[kind]),
				text('div', '保存并应用后，回到此处完成登录。移除应用配置时请清空整组信息。', { class: 'cl-account-help' })
			]);
			const edit = button(title, async () => {
				if (!fields) return profiles.edit(kind);
				fields.hidden = !fields.hidden;
				edit.setAttribute('aria-expanded', String(!fields.hidden));
				edit.textContent = fields.hidden ? title : '收起设置';
				if (!fields.hidden) fields.querySelector('select,input:not([type="hidden"])')?.focus({ preventScroll: true });
			}, 'cl-account-edit');
			if (kind === 'bili') edit.setAttribute('aria-label', '配置哔哩哔哩应用');
			if (fields) {
				edit.setAttribute('aria-controls', fields.id);
				edit.setAttribute('aria-expanded', 'false');
				fields.addEventListener('input', instructions);
				fields.addEventListener('change', instructions);
			}
			const group = E('div', { class: 'cl-account-group', 'data-provider': kind }, [
				E('div', { class: 'cl-account-head' }, [
					E('span', { class: 'cl-account-icon' }, [setup.icon(icon)]),
					E('div', {}, [text('h3', label), E('div', { class: 'cl-account-hint' },
						[text('span', hint), ' ', external(more, url)])]),
					...(writable() && title ? [edit] : [])
				]), ...(fields ? [fields] : []), list
			]);
			panels[kind].node = group;
			return group;
		}
		root = E('div', { class: 'cl-accounts' }, [
			E('div', { class: 'cl-next', role: 'status' }, [setup.icon('info'), tip]), message,
			group('bili', 'bili', '哔哩哔哩', '需要获批的开放平台应用。先配置应用，再授权主播账号。弹幕和开播需分别获权。',
				'配置应用', 'https://openhome.bilibili.com/', '开放平台'),
			...(configured().some(row => row.kind === 'douyin') ? [
				group('douyin', 'phone', '已有的抖音开播设备', '仅管理已接入的设备。需要自备获批的手机应用和配套服务，普通抖音 App 无法接收请求。',
					'', 'https://developer.open-douyin.com/capacity-center-page/capacity-detail/7205180718773714981', '接入条件')
			] : []),
			...(fields.dy_client ? [
				group('douyin_web', 'web', '已有的抖音网站授权', '只用于核对昵称，不能开播、获取推流地址或读取弹幕。',
					'编辑网站设置', 'https://developer.open-douyin.com/docs/resource/zh-CN/dop/ability/open-data/get-user-info-solution', '用户信息权限')
			] : [])
		]);
		requestAnimationFrame(() => {
			if (first !== updates || !root.isConnected) return;
			root.closest('[data-tab]')?.addEventListener('cbi-tab-active', changed);
			if (writable()) {
				instructions();
				if (root.closest('[data-tab-active="true"]')) changed();
			} else tip.textContent = '设置平台接入需要管理员权限。';
		});
		return root;
	}
	return { render, refresh };
}

function init(node) {
	const route = () => {
		if (['#accounts', '#chat', '#media'].includes(location.hash)) select(location.hash.slice(1));
	};
	node.addEventListener('click', ev => {
		const tab = ev.target.closest('.cbi-tabmenu li[data-tab]')?.dataset.tab;
		if (!tab) return;
		const url = new URL(location.href);
		if (tab === 'accounts' || ['#accounts', '#chat', '#media'].includes(url.hash)) {
			url.hash = tab;
			history.replaceState(history.state, '', url);
		}
	});
	window.addEventListener('hashchange', route);
	requestAnimationFrame(route);
}

return baseclass.extend({ settings, manager, select, init });
