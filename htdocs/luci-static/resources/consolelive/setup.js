'use strict';
'require baseclass';

// Short, task-based labels. The keys are the existing UCI values.
const video = {
	rtmp: {
		title: '直接推到一个平台', tag: 'RTMP / RTMPS',
		hint: '有平台授权的推流地址，路由器直接把画面转给平台。',
		heading: '平台推流信息',
		next: '从平台复制推流信息。启动发送端后，到平台确认画面和声音。'
	},
	http: {
		title: '局域网观看', tag: 'HTTP-FLV',
		hint: '用同一个链接在多台设备观看，也可以交给电脑直播软件开播。',
		heading: '播放链接',
		next: '开始推流后，复制本页顶部的播放链接，在支持 HTTP-FLV 的播放器中打开，或添加到直播软件允许的网络视频来源。'
	},
	studio: {
		title: '多平台或临时地址', tag: '最多 8 个目标',
		hint: '需各平台允许同时直播。也可用单场地址或获批的开播应用。',
		heading: '多平台设置',
		next: '添加目标后，勾选需要自动启用的平台。保存并应用后，可在本页顶部填本场地址、授权账号或单独启停每个平台。'
	},
	lan: {
		title: '发给电脑上的 VLC', tag: 'UDP',
		hint: '路由器主动发送画面，电脑用 VLC 在 12340 端口接收。',
		heading: '接收画面的电脑',
		next: '在电脑上用 VLC 打开 udp://@:12340，再启动发送端，检查预览和声音。'
	}
};

const paths = {
	bili: 'M3 6h18v14H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1ZM7 2l4 4m6-4-4 4m-6 6 2-1m6 0 2 1M10 15q2 2 4 0',
	phone: 'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM10 5h4m-3 14h2M9 12l2 2 4-5',
	web: 'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM2 9h20M6 6.5h.1m3 0h.1M9 13h6m-6 3h3',
	game: 'M7 6h10c2.2 0 3.3 1.5 3.8 4l1.1 6.5c.5 3-2.3 4-4 2L15.5 16h-7l-2.4 2.5c-1.7 2-4.5 1-4-2L3.2 10C3.7 7.5 4.8 6 7 6ZM6 11h4M8 9v4m7-1h.1M18 10h.1',
	rtmp: 'M12 20V7m-5 5 5-5 5 5M6 18H5a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3h14a3 3 0 0 1 3 3v9a3 3 0 0 1-3 3h-1',
	http: 'M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM8 21h8m-4-3v3m-2-13 5 3-5 3Z',
	studio: 'M9 2h6v5H9zM2 17h7v5H2zM15 17h7v5h-7zM12 7v5m-6.5 5v-5h13v5',
	lan: 'M4 7V5h16v12H4v-3M2 20h20M2 10.5h11m-3-3 3 3-3 3',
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
				E('span', { id: detail, class: 'cl-hint' }, [
					E('span', { class: 'cl-tag' }, item.tag),
					E('span', {}, item.hint)
				])
			]);
		});
		widget.classList.add('cl-choices');
		widget.replaceChildren(...labels);
		return E('fieldset', { class: 'cl-question' }, [E('legend', {}, title), widget]);
	};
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

function layout(section, accounts, select) {
	// LuCI counts every invalid input in a tab, even after a dependency hides
	// it. Clear only the hidden marker. LuCI revalidates when it shows again.
	const check = section.checkDepends.bind(section);
	section.checkDepends = function(...args) {
		const changed = check(...args);
		if (changed) {
			for (const input of this.map.root.querySelectorAll('.cbi-value.hidden .cbi-input-invalid'))
				input.classList.remove('cbi-input-invalid');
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
			const heading = E('span');
			const step = E('span');
			const refresh = () => {
				const item = video[mode.querySelector('input:checked')?.value];
				heading.textContent = item?.heading || '直播设置';
				step.textContent = item?.next || '请选择一种开播方式。';
			};
			mode.addEventListener('change', refresh);
			refresh();
			nodes.append(mode,
				E('div', { class: 'cl-columns' }, [
					fields('接收视频', take('ps5_redirect', 'interface', 'publisher')),
					fields(heading, take('url', 'key', 'grace', 'preview', 'http_scope', 'pc', 'http_limit', 'reuse_link'))
				]),
				...take('_targets'),
				E('div', { class: 'cl-next', role: 'status' }, [icon('info'), step]),
				E('div', { class: 'cl-relay-gate' }, take('enabled', 'approved')));
		}
		else if (tab === 'accounts') {
			nodes.append(accounts.render(take));
		}
		else if (tab === 'chat') {
			const shortcut = E('button', { type: 'button', class: 'btn cl-account-edit cl-account-shortcut' }, '前往账号管理');
			shortcut.addEventListener('click', () => select('accounts'));
			nodes.append(...take('bili_chat'),
				E('div', { class: 'cl-columns' }, [
					fields('直播间', [...take('bili_profile'), shortcut]),
					fields('本地显示', [...take('ps5_chat', 'blocked'),
						E('p', { class: 'cl-account-hint' }, '只显示正文，停播、断开或失去授权时清除。请勿公开分享看板。')])
				]));
		}
		return nodes;
	};
}

return baseclass.extend({ icon, emblem, wordmark, choices, video, layout, passwordButtons });
