/* Bilingual UI for slidecast studio / recorder.
 *
 * Loaded before the page scripts. Static markup carries data-i18n / data-i18n-ph /
 * data-i18n-title; dynamic strings call I18N.t() and pages re-render on the
 * `langchange` event. The language is persisted in localStorage and defaults to the
 * browser language. Requests go through I18N.api() so the server can localize its own
 * error messages via the X-Lang header.
 */
(function (global) {
  'use strict';

  var STORE = 'sc_lang';

  var DICT = {
    zh: {
      /* ---- shared */
      'app.title': 'slidecast studio · 语料 → PPT → 讲解视频',
      'app.sub': '上传语料 → 选音色（可用自己的声音）→ 出片 → 在线看成果',
      'common.job': '任务',
      'common.examples': '论文 / 文章页 / 视频站',
      'common.cached': '（缓存）',
      'common.unit.sps': '字/秒',
      'common.unit.chars': '字',
      'common.seconds': '秒',

      /* ---- step 1 */
      's1.title': '上传语料',
      's1.drop.big': '把文件拖进来，或点这里选择',
      's1.drop.hint': 'PDF / Word / PPT / Markdown / TXT / HTML / CSV / 视频 / 音频，单文件 ≤ 2GB',
      's1.url.label': '或者贴一个链接（论文 / 文章页 / 视频站）：',
      's1.url.ph': 'https://arxiv.org/abs/1706.03762  或  https://www.bilibili.com/video/BV…',
      's1.url.btn': '导入',
      's1.url.empty': '先贴一个链接',
      's1.url.checking': '正在校验链接…',
      's1.uploading': '上传中…',

      /* ---- step 2 */
      's2.title': '选音色',
      'tab.edge': '预置音色',
      'tab.clone': '克隆我的声音',
      'edge.note': 'edge-tts，秒出，不需要任何模型。',
      'clone.group': '已切好的参考片段（点一段当音色，或先试听）',
      'clone.empty': '还没有参考片段 —— 下面录一段，或者上传已有的录音。',
      'clone.ready': '这些是从你的录音里切出来的原始片段（不是合成）。',
      'clone.audition': '试听',
      'clone.recommended': '推荐',
      'clone.auditionThis': '试听验收这段',

      'rec.group': '录一段新声音',
      'rec.expand': '（展开）',
      'rec.collapse': '（收起）',
      'rec.start': '● 开始录音',
      'rec.stop': '■ 停止并体检',
      'rec.redo': '● 重新录音',
      'rec.hint.idle': '照着下面的稿子念，读到 30 秒以上再停；安静房间、离麦 20–30cm、一字不差。',
      'rec.hint.recording': '正在录音…读到 30 秒以上再停。',
      'rec.hint.uploading': '上传并体检中…',
      'rec.hint.done': '录好了，看下面的体检结果。',
      'rec.hint.mic': '拿不到麦克风：{msg} —— 要用 http://localhost 或 https 打开（局域网 IP 走 http 会被浏览器拒绝）',
      'rec.script': '看朗读稿',
      'rec.upload.summary': '已经有录音文件？直接上传（m4a / mp3 / wav / webm）',
      'rec.loading': '加载中…',

      'split.btn': '切成克隆参考片段',
      'split.hint': '本地 ASR，约 20–40 秒',
      'split.busy': 'ASR 切分中…（首次加载模型约 20–40 秒）',
      'split.failed': '失败：{msg}',

      'sample.title': '试听验收',
      'sample.disclaimer': '合成语音，不是实录',
      'sample.busy': '用这段参考合成试听…（f5 首次加载模型约 20–30 秒）',
      'sample.ref': '参考原声',
      'sample.synth': '合成结果',
      'sample.text': '试听文本：{text}',
      'sample.accept': '✅ 像，就用这段',
      'sample.reject': '❌ 不像，换一段',
      'sample.accepted': '✅ 已选定 {name}，下面出片就用它。',
      'sample.requestFailed': '请求失败：{msg}',

      'chip.duration': '时长',
      'chip.lufs': '响度',
      'chip.peak': '真峰值',
      'chip.snr': '信噪比',
      'chip.rate': '语速',
      'chip.sampleDur': '试听时长',
      'chip.synthTime': '合成耗时',
      'chip.engine': '引擎',
      'chip.ref': '参考',

      'check.ok': '✅ 达标，可以往下切片段。',
      'check.bad': '❌ 建议重录后再切。',

      'field.minutes': '目标时长',
      'field.minutesUnit': '分钟',
      'field.mode': '讲稿模式',
      'field.mode.auto': 'auto（有 LLM 就重写，没有就按原文）',
      'field.mode.script': 'script（原文直接念，最稳）',
      'field.mode.llm': 'llm（强制重写讲稿）',
      'start.btn': '开始出片',
      'start.noFile': '先上传文件',
      'start.noVoice': '选一个音色',
      'start.edgeHint': '预置音色 · 大约 30–60 秒出片',
      'start.cloneHint': '克隆音色 · 每页跑一次 f5，3 分钟片约 2–4 分钟',

      /* ---- step 3 */
      's3.title': '出片中',
      's3.stop': '中止',
      's3.elapsed': '已用 {t}',

      /* ---- step 4 */
      's4.title': '成果验收',
      's4.rerun': '用同样配置重跑',
      's4.newfile': '换个文件',
      's4.delete': '删除这个任务',
      's4.confirmDelete': '删除这个任务的全部产物？',
      'chip.size': '体积',
      'chip.voice': '音色',
      'chip.cloned': '克隆 · {name}',
      'chip.corpus': '语料',
      'dl.mp4': 'mp4',
      'dl.pptx': 'pptx',
      'dl.srt': '字幕 srt',
      'dl.deck': 'deck.json',

      /* ---- history */
      'hist.title': '历史任务',
      'hist.file': '文件',
      'hist.status': '状态',
      'hist.progress': '进度',
      'hist.duration': '时长',
      'hist.empty': '还没有任务',
      'status.uploaded': '待配置',
      'status.queued': '排队',
      'status.running': '渲染中',
      'status.done': '完成',
      'status.failed': '失败',
      'status.canceled': '取消',
      'status.interrupted': '中断',
      'job.kind.cli': '命令行',

      /* ---- stage labels (keys come from the server) */
      'stage.pending': '待配置',
      'stage.queued': '排队',
      'stage.launching': '启动流水线',
      'stage.download': '下载语料',
      'stage.video': '处理视频',
      'stage.corpus': '语料就绪',
      'stage.ingest': '解析材料',
      'stage.author': '生成讲稿',
      'stage.deck': '排版 PPT',
      'stage.voice': '配音',
      'stage.voice_done': '配音完成',
      'stage.render': '渲染画面',
      'stage.mux': '封装视频',
      'stage.done': '完成',
      'stage.failed': '失败',
      'stage.canceled': '已取消',
      'stage.interrupted': '上次中断',
      'stage.no_output': '没有生成视频',

      'foot.text': '所有产物都在本机：<code>jobs/&lt;jobid&gt;/day/</code>（out.mp4 / deck.pptx / deck.json / build/subs.srt），参考音频在 <code>voices/</code>。服务默认只听 127.0.0.1；绑 0.0.0.0 时必须带令牌，别挂公网。',

      /* ---- recorder page */
      'r.title': '声音采集',
      'r.sub': '照下面的稿子录一段，服务端会自动体检并切出克隆用的参考片段。',
      'r.script.title': '朗读稿',
      'r.script.chars': '· {n} 字',
      'r.script.loading': '加载中…',
      'r.script.missing': '读不到 voices/ref.txt',
      'r.req': '要求：安静房间 · 离麦 20–30 cm · <b>{dur}</b> · 一字不差 · 不要念标题',
      'r.target': '30–60 秒',
      'r.rec.title': '录音',
      'r.rec.start': '● 开始录音',
      'r.rec.stop': '■ 停止并提交',
      'r.rec.redo': '● 重新录音',
      'r.rec.hint': '点开始后浏览器会请求麦克风权限。',
      'r.rec.recording': '正在录音…读到 30 秒以上再停，最长别超过 70 秒。',
      'r.rec.uploading': '上传中…',
      'r.rec.uploadingCheck': '上传并体检中…',
      'r.rec.uploaded': '已上传，见下方体检结果。',
      'r.rec.mic': '拿不到麦克风：{msg}（需要用 http://127.0.0.1 或 https 打开）',
      'r.upload.summary': '已经有录音了？直接上传（m4a / mp3 / wav / webm）',
      'r.report.title': '体检结果',
      'r.report.ok': '✅ 达标，可以往下切片段。',
      'r.report.bad': '❌ 建议重录后再切。',
      'r.split.btn': '切成克隆参考片段',
      'r.split.hint': '要走本地 ASR，大约 20–40 秒',
      'r.split.busy': 'ASR 切分中…（首次会加载模型，约 20–40 秒）',
      'r.clips.title': '候选片段',
      'r.clips.hint': '（听了没糊就用带推荐标记的那段）',
      'r.clip.pick': '用这段出片',
      'r.sample.title': '试听验收',
      'r.sample.disclaimer': '合成语音，不是实录',
      'r.sample.busy': '正在用这段参考合成试听…（f5 首次要加载模型，约 20–30 秒）',
      'r.sample.hint': '先听「合成结果」：音色接不接近、语速对不对、有没有吃字卡顿。数字和分句最容易露馅。',
      'r.next.title': '下一步',
      'r.next.hint': '出片时带上这几个参数：',
      'r.foot': '录音只存在本机 <code style="display:inline;padding:2px 6px">voices/</code> 下，不会外传。服务不加鉴权，别暴露到公网。'
    },

    en: {
      /* ---- shared */
      'app.title': 'slidecast studio · corpus → PPT → narrated video',
      'app.sub': 'Upload material → pick a voice (your own works too) → render → review online',
      'common.job': 'job',
      'common.examples': 'papers / articles / video sites',
      'common.cached': ' (cached)',
      'common.unit.sps': 'chars/s',
      'common.unit.chars': 'chars',
      'common.seconds': 's',

      /* ---- step 1 */
      's1.title': 'Upload material',
      's1.drop.big': 'Drop a file here, or click to choose one',
      's1.drop.hint': 'PDF / Word / PPT / Markdown / TXT / HTML / CSV / video / audio, up to 2GB per file',
      's1.url.label': 'Or paste a link (paper / article / video site):',
      's1.url.ph': 'https://arxiv.org/abs/1706.03762  or  https://www.bilibili.com/video/BV…',
      's1.url.btn': 'Import',
      's1.url.empty': 'Paste a link first',
      's1.url.checking': 'Checking the link…',
      's1.uploading': 'Uploading…',

      /* ---- step 2 */
      's2.title': 'Pick a voice',
      'tab.edge': 'Built-in voices',
      'tab.clone': 'Clone my voice',
      'edge.note': 'edge-tts: instant, no model needed.',
      'clone.group': 'Reference clips already cut (click one to use it, or audition first)',
      'clone.empty': 'No reference clips yet — record one below, or upload an existing recording.',
      'clone.ready': 'These are raw clips cut from your recording (not synthesized).',
      'clone.audition': 'Audition',
      'clone.recommended': 'recommended',
      'clone.auditionThis': 'Audition this clip',

      'rec.group': 'Record a new voice',
      'rec.expand': '(expand)',
      'rec.collapse': '(collapse)',
      'rec.start': '● Start recording',
      'rec.stop': '■ Stop and check',
      'rec.redo': '● Record again',
      'rec.hint.idle': 'Read the script below and go past 30 seconds; quiet room, 20-30cm from the mic, word for word.',
      'rec.hint.recording': 'Recording… keep going past 30 seconds before you stop.',
      'rec.hint.uploading': 'Uploading and checking…',
      'rec.hint.done': 'Recorded. See the diagnosis below.',
      'rec.hint.mic': 'Cannot get the microphone: {msg} — open this over http://localhost or https (a LAN IP on http is refused by the browser)',
      'rec.script': 'Show the script',
      'rec.upload.summary': 'Already have a recording? Upload it (m4a / mp3 / wav / webm)',
      'rec.loading': 'Loading…',

      'split.btn': 'Cut into clone references',
      'split.hint': 'local ASR, about 20-40 seconds',
      'split.busy': 'Cutting with ASR… (first run loads the model, about 20-40 seconds)',
      'split.failed': 'failed: {msg}',

      'sample.title': 'Audition before committing',
      'sample.disclaimer': 'synthesized speech, not a recording',
      'sample.busy': 'Synthesizing an audition from this clip… (first f5 run loads the model, about 20-30 seconds)',
      'sample.ref': 'reference',
      'sample.synth': 'synthesized',
      'sample.text': 'Audition text: {text}',
      'sample.accept': '✅ Sounds right, use it',
      'sample.reject': '❌ Not convincing, try another',
      'sample.accepted': '✅ Selected {name}; the next render will use it.',
      'sample.requestFailed': 'request failed: {msg}',

      'chip.duration': 'duration',
      'chip.lufs': 'loudness',
      'chip.peak': 'true peak',
      'chip.snr': 'SNR',
      'chip.rate': 'speaking rate',
      'chip.sampleDur': 'audition length',
      'chip.synthTime': 'synthesis time',
      'chip.engine': 'engine',
      'chip.ref': 'reference',

      'check.ok': '✅ All checks passed, you can cut clips.',
      'check.bad': '❌ Record again before cutting.',

      'field.minutes': 'Target length',
      'field.minutesUnit': 'minutes',
      'field.mode': 'Script mode',
      'field.mode.auto': 'auto (rewrite with an LLM when available, otherwise use the source text)',
      'field.mode.script': 'script (read the source text, most predictable)',
      'field.mode.llm': 'llm (force a rewritten script)',
      'start.btn': 'Render',
      'start.noFile': 'upload a file first',
      'start.noVoice': 'pick a voice',
      'start.edgeHint': 'built-in voice · renders in about 30-60 seconds',
      'start.cloneHint': 'cloned voice · f5 runs per slide, a 3-minute video takes 2-4 minutes',

      /* ---- step 3 */
      's3.title': 'Rendering',
      's3.stop': 'Stop',
      's3.elapsed': '{t} elapsed',

      /* ---- step 4 */
      's4.title': 'Review',
      's4.rerun': 'Rerun with the same config',
      's4.newfile': 'Use another file',
      's4.delete': 'Delete this job',
      's4.confirmDelete': 'Delete every artifact of this job?',
      'chip.size': 'size',
      'chip.voice': 'voice',
      'chip.cloned': 'clone · {name}',
      'chip.corpus': 'corpus',
      'dl.mp4': 'mp4',
      'dl.pptx': 'pptx',
      'dl.srt': 'subtitles srt',
      'dl.deck': 'deck.json',

      /* ---- history */
      'hist.title': 'Jobs',
      'hist.file': 'file',
      'hist.status': 'status',
      'hist.progress': 'progress',
      'hist.duration': 'length',
      'hist.empty': 'no jobs yet',
      'status.uploaded': 'awaiting config',
      'status.queued': 'queued',
      'status.running': 'rendering',
      'status.done': 'done',
      'status.failed': 'failed',
      'status.canceled': 'canceled',
      'status.interrupted': 'interrupted',
      'job.kind.cli': 'CLI',

      /* ---- stage labels */
      'stage.pending': 'awaiting config',
      'stage.queued': 'queued',
      'stage.launching': 'launching pipeline',
      'stage.download': 'downloading corpus',
      'stage.video': 'processing video',
      'stage.corpus': 'corpus ready',
      'stage.ingest': 'parsing material',
      'stage.author': 'writing script',
      'stage.deck': 'laying out slides',
      'stage.voice': 'synthesizing voice',
      'stage.voice_done': 'voice done',
      'stage.render': 'rendering frames',
      'stage.mux': 'muxing video',
      'stage.done': 'done',
      'stage.failed': 'failed',
      'stage.canceled': 'canceled',
      'stage.interrupted': 'interrupted last time',
      'stage.no_output': 'no video produced',

      'foot.text': 'Everything stays on this machine: <code>jobs/&lt;jobid&gt;/day/</code> (out.mp4 / deck.pptx / deck.json / build/subs.srt) and the reference audio under <code>voices/</code>. The service listens on 127.0.0.1 by default; binding 0.0.0.0 requires a token and must not face the public internet.',

      /* ---- recorder page */
      'r.title': 'Voice capture',
      'r.sub': 'Read the script below into the mic; the server diagnoses it and cuts reference clips for cloning.',
      'r.script.title': 'Reading script',
      'r.script.chars': '· {n} chars',
      'r.script.loading': 'Loading…',
      'r.script.missing': 'cannot read voices/ref.txt',
      'r.req': 'Requirements: quiet room · 20-30 cm from the mic · <b>{dur}</b> · word for word · do not read the headings',
      'r.target': '30-60 seconds',
      'r.rec.title': 'Recording',
      'r.rec.start': '● Start recording',
      'r.rec.stop': '■ Stop and submit',
      'r.rec.redo': '● Record again',
      'r.rec.hint': 'The browser will ask for microphone permission once you start.',
      'r.rec.recording': 'Recording… go past 30 seconds, and stay under 70.',
      'r.rec.uploading': 'Uploading…',
      'r.rec.uploadingCheck': 'Uploading and checking…',
      'r.rec.uploaded': 'Uploaded — see the diagnosis below.',
      'r.rec.mic': 'Cannot get the microphone: {msg} (open this over http://127.0.0.1 or https)',
      'r.upload.summary': 'Already have a recording? Upload it (m4a / mp3 / wav / webm)',
      'r.report.title': 'Diagnosis',
      'r.report.ok': '✅ All checks passed, cut the clips.',
      'r.report.bad': '❌ Record again before cutting.',
      'r.split.btn': 'Cut into clone references',
      'r.split.hint': 'runs local ASR, about 20-40 seconds',
      'r.split.busy': 'Cutting with ASR… (first run loads the model, about 20-40 seconds)',
      'r.clips.title': 'Candidate clips',
      'r.clips.hint': '(if it sounds clean, use the one marked recommended)',
      'r.clip.pick': 'Render with this clip',
      'r.sample.title': 'Audition before committing',
      'r.sample.disclaimer': 'synthesized speech, not a recording',
      'r.sample.busy': 'Synthesizing an audition from this clip… (first f5 run loads the model, about 20-30 seconds)',
      'r.sample.hint': 'Listen to the synthesized take: is the timbre close, is the rate right, are words being swallowed? Numbers and clause breaks give it away first.',
      'r.next.title': 'Next step',
      'r.next.hint': 'Pass these flags when you render:',
      'r.foot': 'Recordings stay on this machine under <code style="display:inline;padding:2px 6px">voices/</code>. The service has no authentication, so never expose it publicly.'
    }
  };

  function detect() {
    try {
      var saved = localStorage.getItem(STORE);
      if (saved === 'zh' || saved === 'en') return saved;
    } catch (e) { /* private mode */ }
    var n = (navigator.language || 'zh').toLowerCase();
    return n.indexOf('zh') === 0 ? 'zh' : 'en';
  }

  var lang = detect();

  function t(key, vars) {
    var table = DICT[lang] || DICT.zh;
    var s = table[key];
    if (s === undefined) s = DICT.zh[key];
    if (s === undefined) return key;
    if (vars) {
      s = s.replace(/\{(\w+)\}/g, function (m, k) {
        return vars[k] === undefined ? m : String(vars[k]);
      });
    }
    return s;
  }

  function apply(root) {
    root = root || document;
    Array.prototype.forEach.call(root.querySelectorAll('[data-i18n]'), function (el) {
      var v = t(el.getAttribute('data-i18n'));
      if (el.hasAttribute('data-i18n-html')) el.innerHTML = v; else el.textContent = v;
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-i18n-ph]'), function (el) {
      el.placeholder = t(el.getAttribute('data-i18n-ph'));
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-i18n-title]'), function (el) {
      el.title = t(el.getAttribute('data-i18n-title'));
    });
  }

  function syncButtons() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-lang-btn]'), function (b) {
      b.textContent = lang === 'zh' ? 'EN' : '中文';
      b.title = lang === 'zh' ? 'Switch to English' : '切换到中文';
    });
  }

  function setLang(next) {
    lang = next === 'en' ? 'en' : 'zh';
    try { localStorage.setItem(STORE, lang); } catch (e) { /* ignore */ }
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
    apply();
    syncButtons();
    window.dispatchEvent(new CustomEvent('langchange', { detail: { lang: lang } }));
  }

  function api(path, opts) {
    opts = opts || {};
    var headers = Object.assign({}, opts.headers || {});
    headers['X-Lang'] = lang;
    return fetch(path, Object.assign({}, opts, { headers: headers }));
  }

  function start() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
    document.title = t(document.body.getAttribute('data-title-key') || 'app.title');
    apply();
    syncButtons();
    Array.prototype.forEach.call(document.querySelectorAll('[data-lang-btn]'), function (b) {
      b.addEventListener('click', function () { setLang(lang === 'zh' ? 'en' : 'zh'); });
    });
  }

  /** Localized label for a job stage: prefers the server's stage_key, falls back to raw text. */
  function stageLabel(job) {
    if (job && job.stage_key) {
      var k = 'stage.' + job.stage_key;
      var v = DICT[lang][k] || DICT.zh[k];
      if (v) return v;
    }
    return (job && job.stage) || '—';
  }

  /** Pick the Chinese or English field of a bilingual server payload. */
  function pick(obj, zhKey, enKey) {
    if (!obj) return '';
    if (lang === 'en') return obj[enKey] !== undefined && obj[enKey] !== '' ? obj[enKey] : obj[zhKey];
    return obj[zhKey];
  }

  function bindToggle() { /* kept for symmetry; start() binds */ }

  global.I18N = {
    t: t, apply: apply, start: start, setLang: setLang, api: api,
    stageLabel: stageLabel, pick: pick, bindToggle: bindToggle,
    get lang() { return lang; }
  };
})(window);
