'use strict';
const $ = id => document.getElementById(id);
const key = location.hash.slice(1) || sessionStorage.getItem('studioKey');
sessionStorage.setItem('studioKey', key);
history.replaceState(null, '', '/');
let lastClips = null, historySignature = '';
let state = {}, run = null, busy = false, historyOpen = false, lastFeed = '', connecting = false;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function api(path, body = {}, headers = {}) {
  const binary = body instanceof Blob;
  const res = await fetch(path, {method:'POST', headers:{
    'Content-Type':binary ? 'application/octet-stream' : 'application/json',
    'X-Studio-Key':key, ...headers}, body:binary ? body : JSON.stringify(body)});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || '录制服务未响应');
  return data;
}
function message(text = '') {
  $('feedback').hidden = !text;
  $('feedback').textContent = text;
}
function humanError(e) {
  if (e.name === 'NotAllowedError') return '未开始录制。可再次点击“开始录制”，在共享窗口选择直播标签页并勾选声音。';
  return e.message || '操作未完成，请重试。';
}
function clipLabel(clips = {}) {
  if (clips.state === 'working') return '正在自动剪辑…';
  if (clips.state === 'ready') return '已导出 ' + clips.count + ' 条高光';
  return clips.message || '';
}
function timecode(ms) {
  const seconds = Math.max(0,Math.floor(ms/1000));
  return [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(n=>String(n).padStart(2,'0')).join(':');
}
function el(tag, text, cls) {
  const node = document.createElement(tag);
  node.textContent = text; if (cls) node.className = cls;
  return node;
}
function paint() {
  const room = state.room || {};
  $('roomDetails').hidden = !room.platform;
  $('roomName').textContent = room.platform ? room.platform + '　' + (room.title || '正在载入直播间…') : '';
  $('connect').disabled = $('demo').disabled = $('url').disabled = !!run || busy;
  $('record').disabled = busy || (!run && !state.ready);
  $('record').classList.toggle('recording', !!run);
  $('record').querySelector('span').textContent = run ? (run.stopping ? '正在保存…' : '停止并保存') : '开始录制';
  $('recStatus').classList.toggle('on', !!run);
  $('recStatus').lastChild.nodeValue = run ? '录制中' : state.ready ? '已连接' : '待机';
  $('audioState').textContent = run ? (state.muted ? '直播播放器已静音' : '已接入标签页音频') : '音频待接入';
  $('format').textContent = run ? run.ext.toUpperCase() + '  /  时 : 分 : 秒' : '时 : 分 : 秒';
  $('guide').textContent = state.health || (run ? (state.muted ? '直播播放器已静音，请在直播窗口打开声音，然后继续录制。' : '录像、弹幕和数据正在写入同一个场次文件夹。') :
    state.ready ? (state.muted ? '直播播放器已静音，请先在直播窗口打开声音。' : state.playing ? '已检测到视频播放。' : '请确认直播已播放。分享页无法播放时，可改用电脑端直播间地址。') +
    ' 点击开始录制，选择该直播标签页并勾选“同时分享标签页音频”。' : '连接直播间后，确认直播正在播放，再开始录制。');
  for (const k of ['online','likes','views']) $(k).textContent = state.metrics?.[k] ?? '—';
  $('chatCount').textContent = run ? state.count + ' 条已录' : state.ready ? '连接预览' : '0 条已录';
  document.querySelectorAll('[data-key]').forEach(b => b.disabled = !state.ready || !!run);
  const rows = state.recent || [];
  const signature = JSON.stringify(rows);
  if (signature !== lastFeed) {
    lastFeed = signature;
    $('feed').replaceChildren(...[...rows].reverse().map(row => {
      const line = el('div','','msg'), text = el('span','');
      const t = row.video_ms != null ? timecode(row.video_ms) : row.time.slice(11,19);
      if (row.author) text.append(el('b',row.author));
      text.append(document.createTextNode(row.text));
      line.append(el('time',t),text);
      return line;
    }));
  }
  $('empty').hidden = rows.length > 0;
  $('empty').querySelector('span').textContent = state.ready && !state.chatFound ? '等待新弹幕，可手动标记弹幕行' : '等待直播间弹幕';
}
async function refresh() {
  state = await api('/state'); paint();
}
async function connect(demo) {
  if (busy || run) return;
  if (!demo && !$('url').value.trim()) { $('url').focus(); return message('请先粘贴直播间分享链接。'); }
  lastClips = null; busy = connecting = true; message(); paint();
  try {
    state = await api('/connect',{demo,url:$('url').value.trim()});
    $('clock').value = '00:00:00'; $('clockLabel').textContent = '录像时间';
    message('直播窗口已打开。确认播放后，切回“同刻 · 直播录制台”开始录制。');
  } catch(e) { message(humanError(e)); }
  finally { busy = connecting = false; paint(); }
}
$('connectForm').onsubmit = e => { e.preventDefault(); connect(false); };
$('demo').onclick = () => connect(true);
$('focus').onclick = () => api('/focus').catch(e => message(humanError(e)));
$('folder').onclick = () => api('/folder').catch(e => message(humanError(e)));
document.querySelectorAll('[data-key]').forEach(b=>b.onclick=()=>api('/pick',{key:b.dataset.key}).catch(e=>message(humanError(e))));

async function startRecording() {
  if (busy || run || !state.ready) return;
  lastClips = null; busy = true; message(); paint();
  let stream, local;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video:{displaySurface:'browser',width:{max:1920},height:{max:1080},frameRate:{ideal:30,max:30}},
      audio:{suppressLocalAudioPlayback:false}, selfBrowserSurface:'exclude', surfaceSwitching:'exclude',
      systemAudio:'exclude',monitorTypeSurfaces:'exclude'
    });
    const track = stream.getVideoTracks()[0], handle = state.room.handle;
    if (track.getCaptureHandle?.()?.handle !== handle)
      throw new Error('选中的不是刚连接的直播间。请重新开始，在“Chrome 标签页”中选中直播窗口。');
    if (!stream.getAudioTracks().length)
      throw new Error('未接入直播声音。请重新开始，共享时勾选“同时分享标签页音频”。');
    const type = ['video/mp4;codecs=avc3.42E028,mp4a.40.2','video/webm;codecs=vp9,opus','video/webm;codecs=vp8,opus'].find(MediaRecorder.isTypeSupported);
    if (!type) throw new Error('当前 Chrome 缺少可用的录像编码器');
    const rec = new MediaRecorder(stream,{mimeType:type,videoBitsPerSecond:5000000,audioBitsPerSecond:128000});
    local = {rec, stream, handle, ext:type.includes('mp4')?'mp4':'webm', chunks:0, pending:Promise.resolve(), fault:'',ended:0,stopping:false};
    run = local;
    rec.ondataavailable = e => {
      if (!e.data.size) return;
      const index = local.chunks++;
      local.pending = local.pending.then(async () => {
        if (local.fault) return;
        const {id} = await local.open;
        for (let attempt = 0; ; attempt++) {
          try {
            await api('/chunk',e.data,{'X-Session':id,'X-Index':String(index)});
            return;
          } catch(e) { if (attempt >= 2) throw e; await sleep(250 * (attempt+1)); }
        }
      }).catch(e => { local.fault = '录像写入中断。' + humanError(e); stopRecording(); });
    };
    rec.onerror = () => { local.fault = '编码器中断，已尝试保存已有片段。'; stopRecording(); };
    rec.onstop = () => finalize(local);
    track.onended = stopRecording;
    track.oncapturehandlechange = () => {
      if (track.getCaptureHandle?.()?.handle !== handle) {
        local.notice = '直播标签页已切换，录制已结束。'; stopRecording();
      }
    };
    $('clockLabel').textContent = '录像时间';
    local.start = Date.now(); rec.start(1000);
    local.open = api('/start',{handle,start:local.start,ext:local.ext});
    await local.open;
    $('preview').srcObject = stream; $('preview').hidden = false;
  } catch(e) {
    if (local?.rec.state === 'recording') {
      local.fault = humanError(e); stopRecording();
    } else {
      stream?.getTracks().forEach(t => t.stop()); run = null;
    }
    message(humanError(e));
  } finally { busy = !!run?.stopping; paint(); }
}
function stopRecording() {
  if (!run || run.stopping) return;
  run.ended = Date.now(); run.stopping = true; busy = true; paint();
  if (run.rec.state !== 'inactive') run.rec.stop();
}
async function finalize(local) {
  busy = true; local.stopping = true; local.ended ||= Date.now();
  local.stream.getTracks().forEach(t => t.stop());
  $('preview').srcObject = null; $('preview').hidden = true;
  try {
    await local.pending;
    const {id} = await local.open;
    const result = await api('/finish',{id,end:local.ended,chunks:local.chunks,complete:!local.fault});
    $('clockLabel').textContent = '上次录像时长'; $('clock').value = timecode(local.ended-local.start);
    const saved = result.status + ' · ' + result.folder;
    lastClips = result.clips?.state === 'working' ? {folder:result.folder, saved} : null;
    message([local.fault || local.notice, saved, clipLabel(result.clips)].filter(Boolean).join(' '));
  } catch(e) { message(local.fault || humanError(e)); }
  finally {
    run = null; busy = false;
    await refresh().catch(()=>{}); paint();
    if (historyOpen) showHistory();
  }
}
$('record').onclick = () => run ? stopRecording() : startRecording();
window.addEventListener('beforeunload', e => { if (run) { e.preventDefault(); e.returnValue=''; } });
setInterval(()=>{ if (run) $('clock').value=timecode((run.ended||Date.now())-run.start); },150);

async function showHistory() {
  historyOpen = true;
  $('history').hidden=false; $('home').hidden=true;
  $('historyTab').classList.add('active'); $('homeTab').classList.remove('active');
  await refreshHistory();
}
async function refreshHistory() {
  try {
    const records=await api('/history');
    if (!historyOpen) return;
    const signature = JSON.stringify(records);
    if (signature === historySignature) return;
    historySignature = signature;
    $('total').textContent=records.length+' 场';
    $('list').replaceChildren(...records.map(r=>{
      const line=el('div','','entry'), block=el('div','');
      block.append(el('strong',r.platform+' · '+(r.title || '直播录制')),el('p',[r.started_at.slice(0,19).replace('T',' '),r.status,r.duration_ms!=null?timecode(r.duration_ms):'',r.comments!=null?r.comments+' 条新增弹幕':'', r.visible_comments?r.visible_comments+' 条开录可见弹幕':''].filter(Boolean).join('　')));
      const summary = clipLabel(r.clips);
      if (summary) block.append(el('p',summary));
      const actions = el('div','','entry-actions');
      if (r.clips?.state === 'ready') {
        const clips = el('button','打开高光 ↗','ghost');
        clips.onclick = () => api('/folder',{folder:r.folder,clips:true}).catch(e=>alert(humanError(e)));
        actions.append(clips);
      } else if (r.status === '已保存' && r.clips?.state !== 'working' && r.clips?.state !== 'empty') {
        const clips = el('button',r.clips?.state === 'failed' ? '重试剪辑' : '剪辑高光','ghost');
        clips.onclick = async () => {
          clips.disabled = true;
          try { await api('/clips',{folder:r.folder}); await refreshHistory(); }
          catch(e) { alert(humanError(e)); }
          finally { clips.disabled = false; }
        };
        actions.append(clips);
      }
      const button=el('button','打开文件夹 ↗','ghost');
      button.onclick=()=>api('/folder',{folder:r.folder}).catch(e=>alert(humanError(e)));
      actions.append(button); line.append(block,actions);return line;
    }));
    if (!records.length) $('list').append(el('p','还没有录制记录。结束录制后，可在这里打开录像和数据。','empty-history'));
  } catch(e) { historySignature = ''; $('list').textContent=humanError(e); }
}
$('historyTab').onclick=showHistory;
$('homeTab').onclick=()=>{ historyOpen=false; $('history').hidden=true; $('home').hidden=false; $('historyTab').classList.remove('active'); $('homeTab').classList.add('active'); };
async function sync() {
  try {
    if (!connecting) {
      await refresh();
      // A refresh or renderer crash leaves playable chunks in the archive.
      if (state.id && !run && !busy) {
        await api('/finish',{id:state.id,end:Date.now(),chunks:-1,complete:false});
        message('录制页已重新载入，已保留此前写入的文件。');
      }
    }
  } catch(e) { message('录制台连接中断，请重新打开应用检查录制记录。'); }
  try {
    if (historyOpen) await refreshHistory();
    const pending = lastClips;
    if (pending) {
      const clips = await api('/clip-status',{folder:pending.folder});
      if (pending === lastClips && clips.state && clips.state !== 'working') {
        message(pending.saved + ' · ' + clipLabel(clips));
        lastClips = null;
      }
    }
  } catch(e) { /* Leave the last saved status on screen until the next poll. */ }
  setTimeout(sync,1000);
}
sync();
