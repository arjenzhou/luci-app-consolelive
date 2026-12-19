'use strict';

(function () {
  const by = id => document.getElementById(id);
  const form = by('form'), code = by('code'), feed = by('feed');
  const labels = { demo:'示例', bili:'B 站', douyin:'抖音', ext:'直播管理' };
  const request = by('request'), manual = by('manual'), retry = by('retry');
  const problem = by('problem'), hint = by('hint');
  let token = '', job = 0, generation = 0, wake = null, base = 32, zoom = 0, retryAt = 0;
  let mini = null, voice = null, cursor = 0, spoken = 0;
  const pip = window.documentPictureInPicture;
  const speech = window.speechSynthesis;
  const visibleMini = () => mini && !mini.win.closed && !mini.win.document.hidden;
  const watching = () => !document.hidden || visibleMini();
  const feedback = message => { by('feedback').textContent = message; };
  const fmt = date => [date.getHours(), date.getMinutes()].map(n => ('0' + n).slice(-2)).join(':');

  function signal(text, mode) {
    if (by('signal').textContent !== text) by('signal').textContent = text;
    by('signal').className = mode || '';
  }

  async function send(fields, leaving) {
    const timeout = new AbortController();
    const limit = setTimeout(() => timeout.abort(), 4200);
    try {
      const res = await fetch('/cgi-bin/livepanel', {
        method:'POST', body:JSON.stringify(fields), cache:'no-store', credentials:'omit',
        headers:{'Content-Type':'application/json'}, redirect:'error', referrerPolicy:'no-referrer',
        signal:timeout.signal, keepalive:!!leaving
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || 'denied');
      return data;
    } finally { clearTimeout(limit); }
  }

  function clear() {
    feed.textContent = '';
    by('empty').hidden = false;
    by('expiry').textContent = '';
    if (mini) {
      mini.feed.textContent = '';
      mini.state.textContent = '';
      mini.empty.hidden = false;
    }
  }

  function silence() {
    const stop = speech && voice;
    spoken = 0;
    voice = null;
    if (stop) speech.cancel();
    by('read').textContent = '本机朗读';
    by('read').setAttribute('aria-pressed', 'false');
  }

  function localVoices() {
    try {
      return speech.getVoices().filter(v => v.localService === true && /^(zh|cmn)(-|$)/i.test(v.lang));
    } catch (_) { return []; }
  }

  function speak(rows) {
    const last = rows[rows.length - 1];
    const fresh = last && last.id > cursor;
    if (last) cursor = Math.max(cursor, last.id);
    if (!voice) return;
    const selected = localVoices().find(v => v.voiceURI === voice.voiceURI);
    if (!selected) {
      silence();
      feedback('本机中文语音不可用，已停止朗读。');
      return;
    }
    if (spoken && !rows.some(row => row.id === spoken)) {
      spoken = 0;
      speech.cancel();
    }
    // No backlog, no markup, and no automatic default voice.
    if (!fresh || speech.speaking || speech.pending || /[<>]/.test(last.text)) return;
    const line = new SpeechSynthesisUtterance(Array.from(last.text).slice(0, 64).join(''));
    line.voice = selected;
    line.lang = selected.lang;
    spoken = last.id;
    line.onerror = () => {
      if (spoken !== last.id || !voice) return;
      silence();
      feedback('朗读已停止，请检查本机中文语音。');
    };
    try { speech.speak(line); } catch (_) { line.onerror(); }
  }

  function closeMini() {
    const current = mini;
    if (!current) return;
    mini = null;
    current.feed.textContent = '';
    current.state.textContent = '';
    if (!current.win.closed) current.win.close();
    by('float').textContent = '弹幕小窗';
    by('float').setAttribute('aria-pressed', 'false');
  }

  async function toggleMini() {
    if (mini) { closeMini(); syncVisibility(); return; }
    if (!token) return;
    const owner = token;
    const button = by('float');
    button.disabled = true;
    let win;
    try {
      win = await pip.requestWindow({width:440, height:254});
      if (owner !== token || win.closed) { win.close(); return; }
      const doc = win.document;
      doc.documentElement.lang = 'zh-CN';
      doc.title = 'ConsoleLive 弹幕';
      // The new window starts at about:blank. Reuse the trusted, loaded stylesheet.
      const rules = document.querySelector('link[rel=stylesheet]').sheet.cssRules;
      const style = new win.CSSStyleSheet();
      style.replaceSync(Array.from(rules, rule => rule.cssText).join('\n'));
      doc.adoptedStyleSheets = [style];
      doc.body.className = document.body.classList.contains('black') ? 'mini black' : 'mini';
      const top = doc.createElement('header'), title = doc.createElement('strong');
      const state = doc.createElement('span'), stop = doc.createElement('button');
      title.textContent = '直播看板';
      state.textContent = '连接中';
      stop.textContent = '断开';
      stop.onclick = leave;
      top.append(title, state, stop);
      const rows = doc.createElement('div'), empty = doc.createElement('div');
      rows.id = 'feed';
      rows.setAttribute('role','log');
      empty.id = 'empty';
      empty.textContent = '等待新弹幕';
      doc.body.append(top, rows, empty);
      mini = {win, feed:rows, state, empty};
      button.textContent = '收起小窗';
      button.setAttribute('aria-pressed', 'true');
      win.addEventListener('pagehide', () => {
        if (mini && mini.win === win) { closeMini(); syncVisibility(); }
      }, {once:true});
      doc.addEventListener('visibilitychange', () => {
        if (mini && mini.win === win) syncVisibility();
      });
      syncVisibility();
    } catch (_) {
      if (win && !win.closed) win.close();
      if (owner === token) feedback('当前浏览器未能开启弹幕小窗，请尝试更新桌面浏览器。');
    } finally { button.disabled = false; }
  }

  function size(delta) {
    // Use the same limit for rendering and controls. Start each step from
    // the visible size, including after a rotation or a large saved default.
    const limit = Math.max(20, Math.min(84, Math.floor(Math.min(innerWidth, innerHeight) / 7)));
    const current = Math.min(limit, Math.max(20, base + zoom));
    const next = Math.min(limit, Math.max(20, current + delta));
    if (delta) zoom = next - base;
    document.documentElement.style.setProperty('--font', next + 'px');
    if (mini && !mini.win.closed)
      mini.win.document.documentElement.style.setProperty('--font', Math.max(16, Math.round(next * .67)) + 'px');
    by('larger').disabled = next >= limit;
    by('smaller').disabled = next <= 20;
  }

  function render(data) {
    by('pair').hidden = true;
    by('board').hidden = false;
    base = data.size || 32;
    size(0);
    signal(data.demo ? '示例弹幕' : data.sources.length ? '已连接' : '正在等弹幕',
           data.demo ? 'demo' : data.sources.length ? 'good' : '');
    by('expiry').textContent = (data.demo ? '演示' : '配对') + '剩余 ' + Math.ceil(data.remain / 60) + ' 分钟';
    if (!document.hidden) paint(feed, by('empty'), data.rows);
    if (visibleMini()) {
      mini.state.textContent = by('signal').textContent;
      paint(mini.feed, mini.empty, data.rows.slice(-5));
    }
    speak(data.rows);
  }

  function paint(container, empty, items) {
    const doc = container.ownerDocument;
    const ids = new Set(items.map(item => String(item.id)));
    const present = new Set();
    for (const row of Array.from(container.children)) {
      if (!ids.has(row.dataset.id)) row.remove();
      else present.add(row.dataset.id);
    }
    for (const item of items) {
      if (present.has(String(item.id))) continue;
      const row = doc.createElement('div');
      row.className = 'entry';
      row.dataset.id = String(item.id);
      const time = doc.createElement('time');
      time.textContent = fmt(new Date(item.at * 1000));
      const tag = doc.createElement('span');
      tag.className = 'tag ' + item.source;
      tag.textContent = labels[item.source];
      const text = doc.createElement('span');
      text.className = 'line';
      text.textContent = item.text;
      row.append(time);
      if (item.source !== 'demo') row.append(tag);
      row.append(text);
      container.append(row);
    }
    empty.hidden = !!items.length;
  }

  async function stayAwake() {
    if (!document.hidden && token && navigator.wakeLock && !wake) {
      try {
        const lock = await navigator.wakeLock.request('screen');
        if (token && !document.hidden) {
          wake = lock;
          lock.addEventListener('release', () => { if (wake === lock) wake = null; });
        } else await lock.release();
      } catch (_) { /* The browser may not support this display mode. */ }
    }
  }

  function reset(message) {
    generation++;
    clearTimeout(job);
    if (wake) wake.release().catch(() => {});
    wake = null; token = ''; zoom = 0; cursor = 0;
    clear();
    silence();
    closeMini();
    feedback('');
    by('board').hidden = true;
    by('pair').hidden = false;
    code.value = '';
    by('notice').textContent = '';
    problem.textContent = message || '';
    form.hidden = true;
    clearTimeout(retryAt);
    request.hidden = manual.hidden = false;
    request.textContent = '申请连接';
    hint.textContent = '申请后，路由器的「直播看板」管理页会收到这台设备的地址。';
    signal('等待配对');
  }

  async function poll() {
    const rev = generation;
    if (!token || !watching()) return;
    try {
      const data = await send({ action:'feed', token });
      if (rev !== generation || !watching()) return;
      render(data);
      job = setTimeout(poll, 1800);
    } catch (err) {
      if (rev === generation) reset('连接已断开。确认看板还有弹幕后，重新申请连接。');
    }
  }

  async function identify() {
    if (window !== window.top || location.protocol !== 'https:') {
      hint.textContent = '请通过可信的 HTTPS 地址直接打开此页。';
      return;
    }
    const rev = ++generation;
    retry.hidden = true;
    problem.textContent = '';
    hint.textContent = '正在确认设备地址…';
    try {
      const info = await send({ action:'identify' });
      if (rev !== generation) return;
      hint.textContent = '申请后，路由器的「直播看板」管理页会收到这台设备的地址。';
      by('ip').textContent = info.ip;
      by('ip').hidden = request.hidden = manual.hidden = false;
      code.disabled = by('submit').disabled = false;
    } catch (err) {
      if (rev !== generation) return;
      hint.textContent = err.message === 'stopped'
        ? '请先在路由器「服务 → ConsoleLive → 直播看板」启用看板。'
        : '无法连接看板。请连接路由器选定的局域网，并核对看板网址。';
      retry.hidden = false;
    }
  }

  function enterCode(sent) {
    form.hidden = false;
    manual.hidden = true;
    hint.textContent = sent
      ? '请在路由器的「直播看板」管理页核对下方地址，点「允许并生成配对码」。'
      : '确认配对码是为下方地址生成的。配对码只能使用一次。';
    request.hidden = sent;
    signal(sent ? '已申请连接' : '等待配对');
    clearTimeout(retryAt);
    if (sent) retryAt = setTimeout(() => {
      if (token) return;
      request.hidden = false;
      request.textContent = '重新申请';
      signal('等待配对');
      hint.textContent = '如果管理页已看不到这台设备的申请，请重新申请。已有配对码可以直接输入。';
    }, 120000);
    problem.textContent = by('notice').textContent = code.value = '';
    code.focus();
  }
  retry.onclick = identify;
  manual.onclick = () => enterCode(false);
  request.onclick = async () => {
    const rev = ++generation;
    request.disabled = manual.disabled = code.disabled = by('submit').disabled = true;
    problem.textContent = by('notice').textContent = '';
    try {
      const answer = await send({action:'request'});
      if (rev !== generation) return;
      by('ip').textContent = answer.ip;
      code.disabled = false;
      enterCode(true);
    } catch (_) {
      if (rev === generation)
        problem.textContent = '暂时无法申请。请确认管理页已有弹幕且没有连接其他设备，或在管理页手动填写上方地址。';
    } finally {
      request.disabled = manual.disabled = code.disabled = by('submit').disabled = false;
    }
  };

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const value = code.value;
    if (!/^[0-9]{8}$/.test(value) || code.disabled) return;
    const rev = ++generation;
    request.disabled = code.disabled = by('submit').disabled = true;
    code.value = '';
    by('notice').textContent = '';
    try {
      const data = await send({ action:'pair', code:value });
      if (rev !== generation) return;
      token = data.token;
      clearTimeout(retryAt);
      if (!document.hidden) {
        render(data);
        stayAwake();
        job = setTimeout(poll, 1800);
      }
    } catch (_) {
      if (rev === generation) {
        by('notice').textContent = '配对失败。请核对地址和 8 位数字，过期后重新申请。';
        request.hidden = false;
        request.textContent = '重新申请';
      }
    } finally {
      request.disabled = code.disabled = by('submit').disabled = false;
      if (!token && rev === generation) code.focus();
    }
  });

  function leave() {
    const old = token;
    reset('');
    if (old) send({ action:'leave', token:old }, true).catch(() => {});
  }
  by('float').hidden = !(pip && pip.requestWindow);
  by('float').onclick = toggleMini;
  function updateVoices() {
    const voices = localVoices();
    by('read').hidden = !window.SpeechSynthesisUtterance || !voices.length;
    if (voice && !voices.some(v => v.voiceURI === voice.voiceURI)) {
      silence();
      feedback('本机中文语音不可用，已停止朗读。');
    }
  }
  if (speech && speech.getVoices) {
    speech.addEventListener?.('voiceschanged', updateVoices);
    updateVoices();
  }
  by('read').onclick = () => {
    if (voice) { silence(); feedback(''); return; }
    voice = localVoices()[0];
    if (!voice) {
      feedback('没有可用的本机中文语音，请先安装离线中文语音包。');
      return;
    }
    by('read').textContent = '停止朗读';
    by('read').setAttribute('aria-pressed', 'true');
    feedback('只读新弹幕。请戴耳机，避免直播麦克风收音。');
  };
  by('leave').onclick = leave;
  by('smaller').onclick = () => size(-4);
  by('larger').onclick = () => size(4);
  window.addEventListener('resize', () => { if (token) size(0); });
  by('dark').onclick = () => {
    const black = document.body.classList.toggle('black');
    by('dark').textContent = black ? '恢复深色' : '纯黑';
    if (mini && !mini.win.closed) mini.win.document.body.classList.toggle('black', black);
  };
  by('full').hidden = !document.fullscreenEnabled;
  by('full').onclick = () => {
    const action = document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
    action.catch(() => {});
  };
  document.addEventListener('fullscreenchange', () => {
    by('full').textContent = document.fullscreenElement ? '退出全屏' : '全屏';
  });
  function syncVisibility() {
    if (!token) return;
    generation++;
    clearTimeout(job);
    if (document.hidden) {
      feed.textContent = '';
      by('expiry').textContent = '';
    }
    if (mini && !visibleMini()) mini.feed.textContent = '';
    if (!watching()) {
      clear();
      silence();
      feedback('');
    } else { poll(); stayAwake(); }
  }
  document.addEventListener('visibilitychange', syncVisibility);
  window.addEventListener('pagehide', leave);
  const clock = () => { by('clock').textContent = fmt(new Date()); };
  clock(); setInterval(clock, 10000);
  identify();
}());
