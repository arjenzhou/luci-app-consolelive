'use strict';
'require baseclass';

// Short, task-based labels. The keys are the existing UCI values.
const video = {
	http: {
		title: '局域网观看',
		hint: '在手机、电视或电脑上观看。',
		heading: 'HTTP-FLV 播放链接'
	},
	rtmp: {
		title: '直接推到一个平台',
		hint: '使用平台提供的推流地址。',
		heading: '平台推流信息',
		next: '填入平台提供的推流信息。开播后，到平台确认画面和声音。'
	},
	studio: {
		title: '多平台或临时地址',
		hint: '使用本场地址，或同时转推至最多 8 个获准目标。',
		heading: '多平台设置',
		next: '添加直播目标并保存。开播前，请逐一确认要启用的平台。'
	}
};

const directPlayback = {
	heading: '发送到电脑',
	next: '在指定电脑的 VLC 中打开网络串流 udp://@:12340，开播后即可观看。'
};

const paths = {
	bili: 'M3 6h18v14H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1ZM7 2l4 4m6-4-4 4m-6 6 2-1m6 0 2 1M10 15q2 2 4 0',
	phone: 'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM10 5h4m-3 14h2M9 12l2 2 4-5',
	web: 'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM2 9h20M6 6.5h.1m3 0h.1M9 13h6m-6 3h3',
	game: 'M7 6h10c2.2 0 3.3 1.5 3.8 4l1.1 6.5c.5 3-2.3 4-4 2L15.5 16h-7l-2.4 2.5c-1.7 2-4.5 1-4-2L3.2 10C3.7 7.5 4.8 6 7 6ZM6 11h4M8 9v4m7-1h.1M18 10h.1',
	rtmp: 'M12 20V7m-5 5 5-5 5 5M6 18H5a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3h14a3 3 0 0 1 3 3v9a3 3 0 0 1-3 3h-1',
	http: 'M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM8 21h8m-4-3v3m-2-13 5 3-5 3Z',
	studio: 'M9 2h6v5H9zM2 17h7v5H2zM15 17h7v5h-7zM12 7v5m-6.5 5v-5h13v5',
	info: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 11v5m0-9v.2',
	pulse: 'M2 12h5l3-8 4 16 3-8h5'
};

function icon(name) {
	const ns = 'http://www.w3.org/2000/svg';
	const svg = document.createElementNS(ns, 'svg');
	const path = document.createElementNS(ns, 'path');
	path.setAttribute('d', paths[name]);
	for (const [key, value] of Object.entries({
		viewBox: '0 0 24 24', width: '22', height: '22', fill: 'none', stroke: 'currentColor',
		'stroke-width': '1.8', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true'
	})) svg.setAttribute(key, value);
	svg.appendChild(path);
	return svg;
}

// Canonical ConsoleLive vector emblem.
function emblem() {
	const ns = 'http://www.w3.org/2000/svg';
	const svg = document.createElementNS(ns, 'svg');
	for (const [key, value] of Object.entries({
		viewBox: '0 0 88 52', width: '44', height: '26', fill: 'none',
		class: 'cl-emblem', 'aria-hidden': 'true'
	})) svg.setAttribute(key, value);
	const arcs = [
		['M 11.5 8.5 C 4.2 17.8 4.2 34.2 11.5 43.5', '2.9', '0.7'],
		['M 18.6 14.0 C 13.4 20.6 13.4 31.4 18.6 38.0', '3.2', '1'],
		['M 76.5 8.5 C 83.8 17.8 83.8 34.2 76.5 43.5', '2.9', '0.7'],
		['M 69.4 14.0 C 74.6 20.6 74.6 31.4 69.4 38.0', '3.2', '1']
	];
	for (const [d, width, opacity] of arcs) {
		const p = document.createElementNS(ns, 'path');
		p.setAttribute('d', d);
		p.setAttribute('class', 'cl-emblem-arc');
		p.setAttribute('stroke-width', width);
		p.setAttribute('stroke-linecap', 'round');
		p.setAttribute('opacity', opacity);
		svg.appendChild(p);
	}
	const pad = document.createElementNS(ns, 'path');
	pad.setAttribute('d', 'M 32.0 14.2 C 35.6 14.2 37.6 16.2 44 16.2 C 50.4 16.2 52.4 14.2 56.0 14.2 C 61.1 14.2 64.1 18.0 65.2 23.4 L 66.8 32.4 C 67.6 37.0 64.6 40.4 60.8 40.4 C 58.3 40.4 56.6 38.9 54.6 36.6 L 52.1 33.7 C 50.9 32.3 49.4 31.8 44 31.8 C 38.6 31.8 37.1 32.3 35.9 33.7 L 33.4 36.6 C 31.4 38.9 29.7 40.4 27.2 40.4 C 23.4 40.4 20.4 37.0 21.2 32.4 L 22.8 23.4 C 23.9 18.0 26.9 14.2 32.0 14.2 Z');
	pad.setAttribute('class', 'cl-emblem-pad');
	pad.setAttribute('stroke-width', '3.4');
	pad.setAttribute('stroke-linejoin', 'round');
	pad.setAttribute('stroke-linecap', 'round');
	svg.appendChild(pad);
	return svg;
}

function wordmark() {
	return E('span', { class: 'cl-wordmark' }, [
		E('span', { class: 'cl-wordmark-prefix' }, 'Console'),
		E('span', { class: 'cl-wordmark-suffix' }, 'Live')
	]);
}

// Keep LuCI's actual radio inputs, including their bindings, validation and
// read-only state. One label covers each complete choice, including its hint.
function choices(option, title, items) {
	option.widget = 'radio';
	for (const [value, item] of Object.entries(items)) option.value(value, item.title);
	const render = option.renderWidget.bind(option);
	option.renderWidget = function(...args) {
		const widget = render(...args);
		const labels = Array.from(widget.querySelectorAll('input[type="radio"]'), input => {
			const item = items[input.value];
			const name = input.id + '-title';
			const detail = input.id + '-hint';
			input.setAttribute('aria-labelledby', name);
			input.setAttribute('aria-describedby', detail);
			return E('label', { class: 'cl-choice', for: input.id }, [
				input, icon(input.value),
				E('strong', { id: name }, item.title),
				E('span', { id: detail, class: 'cl-hint' }, item.hint)
			]);
		});
		widget.classList.add('cl-choices');
		widget.replaceChildren(...labels);
		return E('fieldset', { class: 'cl-question' }, [E('legend', {}, title), widget]);
	};
}

function disclosure(label, options, open = false) {
	const section = E('details', { class: 'cl-advanced' }, [E('summary', {}, label), ...options]);
	section.open = open;
	section.addEventListener('validation-failure', ev => {
		if (!ev.target.closest('.cbi-value.hidden')) section.open = true;
	});
	return section;
}

function fields(title, options) {
	return E('div', { class: 'cl-fields' }, [E('h3', {}, title), ...options]);
}

function passwordButtons(root) {
	for (const input of root.querySelectorAll('input.cbi-input-password')) {
		input.autocomplete = 'new-password';
		input.autocapitalize = 'off';
		input.spellcheck = false;
		const button = input.parentNode.querySelector('button');
		if (!button) continue;
		const name = input.closest('.cbi-value')?.querySelector('.cbi-value-title')?.textContent || '内容';
		const caption = shown => {
			button.textContent = shown ? '隐藏' : '显示';
			button.title = button.textContent + name;
			button.setAttribute('aria-label', button.title);
		};
		caption(false);
		button.addEventListener('click', () => caption(input.type === 'text'));
	}
}

// LuCI parses sibling fields concurrently. If one fails, an earlier write to
// mode or http_scope would otherwise survive a retry with the original value.
function stageSettings(map) {
	const parse = map.parse;
	const data = map.data;
	map.parse = async function(...args) {
		if (this.data !== data) throw new Error('正在保存，请稍后再试。');
		const edits = [];
		const draft = Object.create(data);
		for (const method of ['set', 'unset'])
			draft[method] = (...params) => { edits.push(() => data[method](...params)); };
		// Map.save() binds its follow-up while parse() is still pending.
		draft.save = data.save.bind(data);
		this.data = draft;
		try {
			await parse.apply(this, args);
		} finally {
			this.data = data;
		}
		for (const apply of edits) apply();
	};
}

function layout(section, accounts, select) {
	stageSettings(section.map);
	// A focused input may still dispatch validation on blur. Let it do so
	// before LuCI drops the old widget registry on Save or Reset.
	const redraw = section.map.renderContents;
	section.map.renderContents = function(...args) {
		if (this.root?.contains(document.activeElement)) document.activeElement.blur();
		return redraw.apply(this, args);
	};
	// LuCI counts every invalid input in a tab, even after a dependency hides
	// it. Clear only the hidden marker. LuCI revalidates when it shows again.
	const check = section.checkDepends.bind(section);
	section.checkDepends = function(...args) {
		const changed = check(...args);
		if (changed) {
			for (const input of this.map.root.querySelectorAll('.cbi-value.hidden .cbi-input-invalid'))
				input.classList.remove('cbi-input-invalid');
			for (const input of this.map.root.querySelectorAll('.cbi-value.hidden input.cbi-input-password[type="text"]'))
				input.parentNode.querySelector('button')?.click();
		}
		return changed;
	};
	// Group the rendered options, leaving the form map in charge of UCI,
	// dependency checks and validation on every re-render (including Reset).
	const render = section.renderOptions.bind(section);
	section.renderOptions = async function(tab, id) {
		const nodes = await render(tab, id);
		passwordButtons(nodes);
		const options = new Map(Array.from(nodes.children, el => [el.dataset.name, el]));
		const take = (...keys) => keys.map(key => options.get(key));
		for (const row of options.values()) {
			const label = row.querySelector(':scope > .cbi-value-title');
			if (!label) continue;
			const checkbox = row.querySelector('.cbi-checkbox input[type="checkbox"]');
			const dropdown = row.querySelector('.cbi-dropdown[tabindex]');
			if (checkbox) {
				row.classList.add(row.dataset.name === 'approved' ? 'cl-consent' : 'cl-flag');
				// LuCI's generated checkbox ID differs from its widget ID.
				if (checkbox.nextElementSibling?.matches('label:empty')) checkbox.nextElementSibling.remove();
				label.replaceWith(E('label', { class: 'cbi-value-title', for: checkbox.id }, label.textContent));
			}
			if (dropdown) {
				label.id = row.id + '-title';
				dropdown.setAttribute('role', 'group');
				dropdown.setAttribute('aria-labelledby', label.id);
				const custom = dropdown.querySelector('input[type="text"]');
				if (custom) custom.setAttribute('aria-label', '手动输入' + label.textContent);
			}
			const description = row.querySelector('.cbi-value-description');
			const control = checkbox || dropdown || row.querySelector('select, input:not([type="hidden"])');
			if (description && control) {
				description.id = row.id + '-help';
				control.setAttribute('aria-describedby', description.id);
			}
		}
		if (tab === 'media') {
			const mode = options.get('mode');
			const direct = options.get('_direct');
			const toggle = direct.querySelector('input[type="checkbox"]');
			const source = options.get('ps5_redirect');
			const preview = options.get('preview');
			const iface = section.map.data?.get('consolelive', id, 'interface');
			const network = disclosure('网络设置', take('interface'), !!iface && iface !== 'lan');
			const previewTitle = E('h3', {}, video.http.heading);
			options.get('_playback').prepend(previewTitle);
			const advanced = disclosure('高级设置', take('_direct', 'reuse_link', 'http_limit'), !!toggle?.checked);
			advanced.classList.add('cl-lan-settings');
			const heading = E('span');
			const step = E('span');
			const guidance = E('div', { class: 'cl-next', role: 'status' }, [icon('info'), step]);
			const refresh = () => {
				const value = mode.querySelector('input:checked')?.value;
				const isDirect = value === 'http' && toggle?.checked;
				const item = isDirect ? directPlayback : video[value];
				const localPreview = value === 'studio' && preview.querySelector('input[type="checkbox"]')?.checked;
				previewTitle.hidden = !localPreview;
				advanced.hidden = value !== 'http' && !localPreview;
				heading.textContent = item?.heading || '选择观看方式';
				step.textContent = item ? item.next || '' : '请选择画面去向。';
				guidance.hidden = !step.textContent;
				const ps5 = source.querySelector('select')?.value === '1';
				const label = options.get('publisher').querySelector('.cbi-value-title');
				if (label) label.textContent = ps5 ? 'PS5 的局域网 IP' : '推流设备的局域网 IP';
				const receiver = options.get('pc').querySelector('.cbi-value-title');
				if (receiver) receiver.textContent = isDirect ? '接收电脑的局域网 IP' : '观看设备的局域网 IP';
			};
			for (const row of [mode, source, direct, preview]) row.addEventListener('change', refresh);
			refresh();
			nodes.append(mode,
				E('div', { class: 'cl-columns' }, [
					fields('接收视频', [...take('ps5_redirect', 'publisher', '_ps5_hint', '_ingest'), network]),
					fields(heading, [...take('url', 'key', 'grace', 'preview', '_playback', 'http_scope', 'pc'), advanced])
				]),
				...take('_targets'), guidance,
				E('div', { class: 'cl-relay-gate' }, take('enabled', 'approved')));
		}
		else if (tab === 'accounts') {
			nodes.append(accounts.render(take));
		}
		else if (tab === 'chat') {
			const bili = options.get('bili_profile');
			const apps = bili.querySelector('select');
			if (apps && apps.options.length < 2) apps.disabled = true;
			if (!section.map.readonly) {
				const shortcut = E('button', { type: 'button', class: 'btn cl-account-shortcut' }, '配置应用与授权');
				shortcut.addEventListener('click', () => select('accounts', 'bili'));
				bili.append(shortcut);
			}
			options.get('ext_chat_key').append(disclosure('查看接入方式', [
				E('p', {}, '仅限路由器本机。使用同一密钥，以 Bearer 方式提交弹幕。'),
				E('code', { dir: 'ltr' }, 'POST http://127.0.0.1:18086/v1/comments')
			]));
			const sources = E('fieldset', { class: 'cl-question cl-chat-sources' }, [
				E('legend', {}, ['弹幕来源', E('span', { class: 'cl-source-note' }, '可同时开启')]),
				E('div', { class: 'cl-columns' }, [
					E('div', { class: 'cl-fields cl-chat-source', role: 'group', 'aria-label': '哔哩哔哩官方弹幕' },
						take('bili_chat', 'bili_profile')),
					E('div', { class: 'cl-fields cl-chat-source', role: 'group', 'aria-label': '外部弹幕' },
						take('ext_chat', 'ext_chat_key'))
				])
			]);
			const shared = fields('显示与过滤', [...take('ps5_chat', 'blocked'),
				E('p', { class: 'cl-local-note' }, '所有已开启的来源共用这些设置。只显示正文，停播后清除。')]);
			shared.classList.add('cl-chat-shared');
			nodes.append(sources, shared);
		}
		return nodes;
	};
}

function formActions(footer) {
	// Keep LuCI's action handlers, confirmation modes and permission checks.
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
}

return baseclass.extend({ formActions, icon, emblem, wordmark, choices, video, layout, passwordButtons });
