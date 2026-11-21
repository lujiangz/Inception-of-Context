"""P1 dashboard: Overview + Files sekmeleri (P1 tek başına çalışırken Q&A ve üretim kapalıdır;
P2/P3 sunucusu aynı şablonu tüm 4 sekmeyle açar). Yalnızca stdlib; harici servis yok."""
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

_TEMPLATE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>IoC Dashboard</title>
<style>
 body{font:14px/1.45 -apple-system,sans-serif;margin:0;background:#0f1115;color:#dcdfe4}
 header{padding:14px 24px;border-bottom:1px solid #2a2e35;display:flex;gap:32px;align-items:baseline}
 h1{font-size:16px;margin:0} h3{margin:16px 0 8px} .muted{color:#8a929e;font-size:12px}
 nav{display:flex;gap:4px} nav a{padding:8px 16px;color:#8a929e;text-decoration:none;cursor:pointer}
 nav a.on{color:#fff;border-bottom:2px solid #4f8cff}
 main{display:flex;gap:24px;padding:24px;max-width:1180px;margin:0 auto}
 .page{width:100%} .page .wrap{display:flex;gap:24px;align-items:flex-start}
 .card{background:#171a20;border:1px solid #2a2e35;border-radius:8px;padding:16px}
 .left{flex:2;min-width:0} .right{flex:1;min-width:0}
 table{width:100%;border-collapse:collapse;font-size:13px}
 td,th{padding:6px 8px;border-bottom:1px solid #262a31;text-align:left}
 tr.pick{cursor:pointer} tr.pick:hover,tr.pick.on{background:#202530}
 .num{color:#4f8cff;font-weight:600}
 ul#stream,ul#sources{max-height:360px;overflow:auto;margin:0;padding-left:0;font-size:12px;list-style:none}
 #stream li,#sources li{padding:4px 0;border-bottom:1px solid #1e2127}
 .t{color:#8a929e;margin-right:8px} .tag{display:inline-block;min-width:64px}
 .tag.indexed,.tag.updated,.tag.ok{color:#4f8cff} .tag.deleted,.tag.fail{color:#ff6b6b}
 .grids{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin-bottom:24px}
 .stat{background:#171a20;border:1px solid #2a2e35;border-radius:8px;padding:12px 16px;overflow:hidden;text-overflow:ellipsis}
 .stat b{font-size:15px;display:block;word-break:break-all}
 footer{color:#8a929e;font-size:12px;padding:0 24px 24px}
 textarea,input,button,select{font:inherit;background:#0f1115;color:#dcdfe4;
   border:1px solid #2a2e35;border-radius:6px}
 input[type=number]{padding:4px 6px;width:58px}
 textarea{width:100%;min-height:64px;padding:8px;box-sizing:border-box}
 button{background:#4f8cff;border-color:#4f8cff;color:#fff;cursor:pointer;padding:8px 18px}
 button:disabled{opacity:.5}
 .ans{white-space:pre-wrap;background:#171a20;border:1px solid #2a2e35;border-radius:8px;
   padding:12px 16px;margin:8px 0;font-size:13px}
 .ans pre{white-space:pre-wrap;word-break:break-all;background:#0f1115;border:1px solid #262a31;
   border-radius:6px;padding:8px;margin:6px 0 0;max-height:420px;overflow:auto;font-size:12px}
 details summary{cursor:pointer} details pre{white-space:pre-wrap;background:#0f1115;
   border:1px solid #262a31;border-radius:6px;padding:8px;margin:6px 0;max-height:220px;overflow:auto}
 .bar{display:inline-block;width:90px;height:8px;vertical-align:middle;background:#262a31;
   border-radius:4px;overflow:hidden;margin-right:6px}
 .bar i{display:block;height:100%;background:#4f8cff;border-radius:4px}
 pre.diff{white-space:pre;background:#0f1115;border:1px solid #262a31;border-radius:6px;
   padding:8px;margin:6px 0;font-size:12px;overflow:auto;max-height:340px}
 pre.diff .add{background:#12331d;color:#7ddba3;display:block}
 pre.diff .del{background:#3a1219;color:#ff9b9b;display:block}
 pre.diff .meta{color:#8a929e;display:block}
 .codeview{font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:#0f1115;
   border:1px solid #262a31;border-radius:6px;overflow:auto;max-height:560px;padding:6px 0}
 .cline{display:flex;padding:0 10px;white-space:pre}
 .cline.in{border-left:3px solid #4f8cff;padding-left:7px}
 .cline .ln{color:#5c6370;min-width:36px;text-align:right;padding-right:10px;user-select:none}
 .cbound{font:11px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;padding:2px 10px;margin:2px 8px;
   border-radius:4px;background:#1a2438;color:#8cb4ff;border-left:3px solid #4f8cff}
 .cbound.class{background:#261e38;color:#c79eff;border-left-color:#a86bff}
 .cbound.module,.cbound.config,.cbound.block{background:#1c2924;color:#8ce0b1;border-left-color:#3fb97a}
 .cbound.end{opacity:.7;font-size:10px;padding:1px 10px;margin-bottom:4px}
 .chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 10px}
 .chip{font-size:11px;padding:2px 8px;border-radius:12px;background:#202530;color:#b8c0cc;border:1px solid #2e3440}
</style></head><body>
<header><h1>IoC</h1>
 <nav id="topnav">
  <a class="on" data-page="page1">Overview</a>
  <a data-page="page_files">Files</a>
  __EXTRA_NAV__
 </nav>
 <span class="muted">100% local</span></header>
<main>
 <div class="page" id="page1">
  <div class="wrap">
   <div class="left">
    <div class="grids" id="stats"></div>
    <div class="card"><h3 style="margin-top:0">Files / chunks</h3>
     <table><thead><tr><th>path</th><th style="width:90px">chunks</th></tr></thead>
     <tbody id="files"></tbody></table></div>
   </div>
   <div class="card right"><h3 style="margin-top:0">Live activity</h3><ul id="stream"></ul></div>
  </div>
 </div>
 <div class="page" id="page_files" style="display:none">
  <div class="wrap">
   <div class="card right" style="flex:0 0 270px">
    <h3 style="margin-top:0">Target files</h3>
    <table><thead><tr><th>path</th><th style="width:60px">chunks</th></tr></thead>
    <tbody id="flist"></tbody></table>
   </div>
   <div class="card left" style="flex:1">
    <div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px">
     <h3 style="margin-top:0" id="ftitle">Dosya seçin</h3>
     <span class="muted" id="fmeta"></span>
    </div>
    <div class="chips" id="fchips"></div>
    <div class="codeview" id="fcode"><div style="padding:8px 12px" class="muted">Soldan bir dosya seçin.</div></div>
   </div>
  </div>
 </div>
 __EXTRA_PAGES__
</main>
<footer>__FOOTER__</footer>
<script>
let currentFile = null;
let seenEventIds = new Set();
function showPage(id){
  document.querySelectorAll('#topnav a').forEach(a=>a.classList.toggle('on', a.dataset.page===id));
  document.querySelectorAll('.page').forEach(el=>{ el.style.display = (el.id===id)?'block':'none'; });
  if(id==='page_files' && !currentFile && window._lastFiles && window._lastFiles.length){
    openFile(window._lastFiles[0].path);
  }
}
document.querySelectorAll('#topnav a').forEach(a=>{
  a.addEventListener('click',()=>showPage(a.dataset.page));
});
const esc=s=>String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
fetch('/api/status').then(r=>r.json()).then(render).catch(()=>{});
setInterval(()=>fetch('/api/status').then(r=>r.json()).then(render).catch(()=>{}), 5000);
function render(st){
  window._lastFiles = st.files || [];
  const tile=(k,v)=>'<div class="stat"><span class="muted">'+esc(k)+'</span><b>'+esc(v)+'</b></div>';
  document.getElementById('stats').innerHTML =
    tile('indexed chunks', st.chunks) + tile('files', st.files.length) +
    tile('target', st.target) +
    tile('embedding', (st.embedding_model||'').split(' ')[0]) + tile('LLM (Q&A)', st.llm_model) + tile('LLM (patch)', st.patch_model||'-');
  document.getElementById('files').innerHTML = st.files.map(x =>
    '<tr class="pick" data-p="'+esc(x.path)+'"><td>'+esc(x.path)+'</td><td class="num">'+x.chunks+'</td></tr>').join('');
  document.querySelectorAll('#files tr.pick').forEach(tr=>{
    tr.onclick=()=>{ currentFile=tr.dataset.p; showPage('page_files'); openFile(currentFile); };
  });
  document.getElementById('flist').innerHTML = st.files.map(x =>
    '<tr class="pick'+(currentFile===x.path?' on':'')+'" data-p="'+esc(x.path)+'"><td>'+esc(x.path)+'</td><td class="num">'+x.chunks+'</td></tr>').join('');
  document.querySelectorAll('#flist tr.pick').forEach(tr=>{
    tr.onclick=()=>openFile(tr.dataset.p);
  });
  const sel=document.getElementById('qfile');
  if(sel && sel.options.length!==st.files.length+1){
    const prev=sel.value;
    sel.innerHTML='<option value="">(tüm indeks)</option>'+
      st.files.map(f=>'<option value="'+esc(f.path)+'">'+esc(f.path)+'</option>').join('');
    sel.value=prev;
  }
}
async function openFile(path){
  currentFile = path;
  document.querySelectorAll('#flist tr.pick').forEach(tr=>tr.classList.toggle('on', tr.dataset.p===path));
  document.getElementById('ftitle').textContent = path;
  document.getElementById('fmeta').textContent = 'yükleniyor...';
  try{
    const [fr, cr] = await Promise.all([
      fetch('/api/file?path='+encodeURIComponent(path)),
      fetch('/api/chunks?path='+encodeURIComponent(path)+'&size=500')
    ]);
    if(!fr.ok || !cr.ok){
      document.getElementById('fcode').innerHTML='<div style="padding:8px 12px" class="tag fail">Dosya okunamadı</div>';
      return;
    }
    const fd = await fr.json();
    const cd = await cr.json();
    const chunks = (cd.chunks || []).map((c, idx)=>({...c, idx: idx+1}));
    const lines = (fd.content || '').split('\n');
    if(lines.length && lines[lines.length-1]==='' && (fd.content||'').endsWith('\n')) lines.pop();
    document.getElementById('fmeta').textContent = lines.length+' satır · '+chunks.length+' mantıksal chunk';
    document.getElementById('fchips').innerHTML = chunks.map(c=>
      '<span class="chip">#'+c.idx+' '+esc(c.kind)+' · L'+c.start+'–L'+c.end+'</span>').join('');
    const starts = {}, ends = {};
    chunks.forEach(c=>{
      (starts[c.start] = starts[c.start] || []).push(c);
      (ends[c.end] = ends[c.end] || []).push(c);
    });
    const html = [];
    for(let i=0;i<lines.length;i++){
      const ln = i+1;
      (starts[ln]||[]).forEach(c=>{
        html.push('<div class="cbound '+esc(c.kind)+'">┌─ chunk #'+c.idx+' · '+esc(c.kind)+' · L'+c.start+'–L'+c.end+'</div>');
      });
      const active = chunks.some(c=>ln>=c.start && ln<=c.end);
      html.push('<div class="cline'+(active?' in':'')+'"><span class="ln">'+ln+'</span><span>'+esc(lines[i])+'</span></div>');
      (ends[ln]||[]).slice().reverse().forEach(c=>{
        html.push('<div class="cbound end '+esc(c.kind)+'">└─ chunk #'+c.idx+' sonu (L'+c.start+'–L'+c.end+')</div>');
      });
    }
    document.getElementById('fcode').innerHTML = html.join('') || '<div style="padding:8px 12px" class="muted">(boş dosya)</div>';
  }catch(e){
    document.getElementById('fcode').innerHTML='<div style="padding:8px 12px" class="tag fail">'+esc(e)+'</div>';
  }
}
const es = new EventSource('/api/events');
es.onmessage = m => {
  if (!m.data) return;
  const e = JSON.parse(m.data);
  if (e.id && seenEventIds.has(e.id)) return;
  if (e.id) seenEventIds.add(e.id);
  addEvent(e);
  if (currentFile && e.path === currentFile && document.getElementById('page_files').style.display !== 'none') {
    openFile(currentFile);
  }
};
function addEvent(e){
  const li = document.createElement('li');
  li.innerHTML = '<span class="t">'+esc(e.t)+'</span><span class="tag '+esc(e.kind)+'">'+esc(e.kind)+
    '</span>'+esc(e.path)+' <span class="muted">'+esc(e.detail||'')+'</span>';
  const ul = document.getElementById('stream'); ul.prepend(li);
  while (ul.children.length > 200) ul.lastChild.remove();
}
__EXTRA_JS__
</script></body></html>"""

_EXTRA_NAV = """<a data-page="page2">Ask &amp; Retrieve</a>
  <a data-page="page3">Patch Loop</a>"""

_EXTRA_PAGES = r""" <div class="page" id="page2" style="display:none">
  <div class="wrap">
   <div class="left">
    <div class="card">
     <textarea id="q" placeholder="Soru yaz... ör: add adında bir fonksiyon var mı? / store.py dosyasında hangi fonksiyonlar var? / görev nasıl eklenir?"></textarea>
     <div style="display:flex;gap:12px;align-items:center;margin:10px 0;flex-wrap:wrap">
      <label class="muted">k = <input id="k" type="number" min="1" max="20" value="5"></label>
      <label class="muted">dosya: <select id="qfile" style="padding:4px"><option value="">(tüm indeks)</option></select></label>
      <label class="muted"><input type="checkbox" id="only" onchange="syncAskBtn()"> sadece retrieval (modele devretmeden)</label>
      <button id="askbtn" onclick="runAsk()">Ask LLM</button>
     </div>
     <div id="out"></div>
    </div>
   </div>
   <div class="card right">
    <h3 style="margin-top:0">Not</h3>
    <span class="muted">İsim soruları ("X var mı?", "hangi fonksiyonlar var?") sembol
    tablosundan deterministik cevaplanır — modele devredilmez. Genel sorular retrieve-then-generate
    (RAG) ile lokal model (Ollama) üzerinden cevaplanır; cevap yalnızca CONTEXT'te bulunan bilgidedir.</span>
   </div>
  </div>
 </div>
 <div class="page" id="page3" style="display:none">
  <div class="wrap">
   <div class="left">
    <div class="card">
     <textarea id="pintent" placeholder="Intent yaz... ör: TaskStore'a tüm görevleri silen clear() metodu ekle / app.py'ye --help bilgisi ekle"></textarea>
     <div style="display:flex;gap:12px;align-items:center;margin:10px 0;flex-wrap:wrap">
      <label class="muted">k = <input id="pk" type="number" min="1" max="20" value="8"></label>
      <label class="muted">max attempts = <input id="pmax" type="number" min="1" max="3" value="3"></label>
      <button id="pbtn" onclick="runPatch()">Run loop</button>
      <label class="muted"><input type="checkbox" id="pdry"> dry-run (diske dokunma)</label>
     </div>
     <div class="muted" style="margin-bottom:8px">üret → sanity → uygula → valide et → (başarısızsa) rollback; en fazla 3 deneme</div>
     <div id="pout"></div>
    </div>
   </div>
   <div class="card right">
    <h3 style="margin-top:0">Kurallar</h3>
    <span class="muted">Patch yapısal JSON'dur (diff/free-text değil). Sert reddetme: marker sızması,
    var olan dosyayı create, 'None'/'null'/boş içerik, stub gövde, %60 küçültme, &gt;3 dosya.
    Apply atomik (*.ioc.tmp + os.replace); doğrulama ioc.config.yml komutu; 3 iterasyon sonunda
    başarısızlık → rollback (birebir eski hedef).</span>
   </div>
  </div>
 </div>"""

_EXTRA_JS = r"""function syncAskBtn(){
  const only=document.getElementById('only').checked;
  document.getElementById('askbtn').textContent = only ? 'Retrieve Only' : 'Ask LLM';
}
async function runAsk(){
  const intent=document.getElementById('q').value.trim(); if(!intent) return;
  const k=Math.max(1, Math.min(20, parseInt(document.getElementById('k').value||'5')||5));
  const only=document.getElementById('only').checked;
  const file=document.getElementById('qfile').value||null;
  const out=document.getElementById('out');
  out.innerHTML='<span class="muted">'+(only?'retrieval çalışıyor...':'model düşünüyor (lokal, birkaç sn)...')+'</span>';
  try{
    const r=await fetch(only?'/api/context':'/api/ask',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({intent,k,file})});
    if(!r.ok){ out.innerHTML='<span class="tag deleted">'+esc(await r.text())+'</span>'; return; }
    const d=await r.json();
    const list=(d.results||d.sources||[]);
    const sources=list.map((s,i)=>
      '<li><span class="num">#'+(i+1)+'</span> <span class="tag">'+esc(s.kind||'')+'</span>'+
      esc(s.path)+':'+s.start+(s.end && s.end!==s.start?'-'+s.end:'')+
      (s.similarity!==undefined?
        ' <span class="bar"><i style="width:'+Math.round(Math.max(0,s.similarity||0)*100)+'%"></i></span>'+
        '<span class="muted">sim '+(+s.similarity||0).toFixed(2)+' · bm25 '+(+s.bm25||0).toFixed(2)+'</span>'
        : (s.name?' <span class="muted">symbol: '+esc(s.name)+'</span>':''))+
      (s.text?'<details><summary class="muted">chunk</summary><pre>'+esc(s.text)+'</pre></details>':'')+'</li>').join('');
    const badge = only ? 'retrieval-only (modele gönderilmedi)'
      : (d.used_model ? ('model: '+(d.model||'LLM')) : 'deterministic (sembol tablosu — model devre dışı)');
    out.innerHTML='<div class="ans"><span class="muted">'+esc(badge)+'</span></div>'+
      (only ? '' : '<div class="ans">'+esc(d.answer||'')+'</div>')+
      (sources?'<h3>Sources (similarity order)</h3><ul id="sources">'+sources+'</ul>'
              :'<div class="muted">Eşleşen kaynak bulunamadı.</div>');
  }catch(e){ out.innerHTML='<span class="tag deleted">'+esc(e)+'</span>'; }
}
async function runPatch(){
  const intent=document.getElementById('pintent').value.trim(); if(!intent) return;
  const k=Math.max(1, Math.min(20, parseInt(document.getElementById('pk').value||'8')||8));
  const max_attempts=Math.max(1, Math.min(3, parseInt(document.getElementById('pmax').value||'3')||3));
  const dry=document.getElementById('pdry').checked;
  const btn=document.getElementById('pbtn'); const out=document.getElementById('pout');
  btn.disabled=true;
  out.innerHTML='<span class="muted">'+(dry?'dry-run önizlemesi':'döngü çalışıyor: üret/uygula/valide')+
    ' (k='+k+', max='+max_attempts+', lokal model)...</span>';
  try{
    const r=await fetch('/api/patch',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({intent,k,max_attempts,dry_run:dry})});
    if(!r.ok){ out.innerHTML='<span class="tag deleted">'+esc(await r.text())+'</span>'; return; }
    const d=await r.json();
    const step=(label,state,text)=>{
      const cls = state==='OK'?'indexed':(state==='FAIL'?'deleted':'muted');
      return '<li><b>'+label+':</b> <span class="tag '+cls+'">'+state+'</span> '+(text?esc(text):'')+'</li>';
    };
    const rows=(d.attempts||[]).map(a=>{
      const g=a.generation||{};
      const sState = a.sanity ? (a.sanity.ok?'OK':'FAIL') : 'SKIP';
      const sText = a.sanity ? (a.sanity.ok?'tüm kurallar geçti':'('+a.sanity.reason+')') : 'önceki adımda durdu';
      const apState = a.apply ? (a.apply.ok?'OK':'FAIL') : 'SKIP';
      const apText = a.apply ? (a.apply.dry_run?'dry-run — diske yazılmadı':
        (a.apply.ok?'dosyalar yazıldı (*.ioc.tmp + os.replace)':(a.apply.error||''))) : 'uygulanmadı';
      const vState = a.validation ? (a.validation.ok?'OK':'FAIL') : 'SKIP';
      const vText = a.validation ? String(a.validation.output||'').slice(0,400) : (dry && a.apply?'dry-run':'çalıştırılmadı');
      return '<div class="card" style="margin:10px 0"><h4 style="margin:0 0 6px">Attempt '+a.n+
        ' <span class="muted">'+(a.ms||0)+'ms'+(a.rolled_back?' · rollback':'')+'</span></h4><ul>'+
        step('generation', g.ok?'OK':'FAIL', g.ok?(g.summary||'özet yok'):a.error)+
        step('sanity check', sState, sText)+
        step('application', apState, apText)+
        step('validation', vState, vText)+
        '</ul></div>';
    }).join('');
    const colorize=df=>df.split('\n').map(l=>{
      if(l.startsWith('---')||l.startsWith('+++')||l.startsWith('@@')) return '<span class="meta">'+esc(l)+'</span>';
      if(l.startsWith('+')) return '<span class="add">'+esc(l)+'</span>';
      if(l.startsWith('-')) return '<span class="del">'+esc(l)+'</span>';
      return esc(l);}).join('\n');
    const diffs=(d.diffs||[]).map(x=>
      '<div class="card" style="margin:10px 0"><h4 style="margin:3px 0">'+esc(x.op)+' · '+esc(x.path)+'</h4>'+
      '<pre class="diff">'+colorize(x.diff||(x.op==='create'?'(yeni dosya)':x.diff))+'</pre></div>').join('');
    const n = (d.attempts||[]).length;
    const attWord = n===1 ? 'attempt' : 'attempts';
    let summaryStatus = d.status;
    if(d.status==='applied') summaryStatus = 'SUCCESS in '+n+' '+attWord+' (applied)';
    else if(d.status==='rolled_back') summaryStatus = 'FAILED after '+n+' '+attWord+' — ROLLED BACK';
    else if(d.status==='dry_run') summaryStatus = 'DRY-RUN OK in '+n+' '+attWord+' (diske yazılmadı)';
    else if(d.status==='dry_run_failed') summaryStatus = 'DRY-RUN FAILED after '+n+' '+attWord;
    out.innerHTML='<div class="ans"><span class="muted">durum: </span><b>'+esc(summaryStatus)+
      '</b> · model: '+esc(d.model)+'</div>'+rows+
      (diffs?'<h3>visual diff</h3>'+diffs:'')+
      '<h3>final patch (JSON)</h3><div class="ans"><pre>'+
      (d.final_patch?esc(JSON.stringify(d.final_patch,null,2)):'(yok — rollback yapıldı)')+'</pre></div>';
    fetch('/api/status').then(r=>r.json()).then(render).catch(()=>{});
  }catch(e){ out.innerHTML='<span class="tag deleted">'+esc(e)+'</span>'; }
  finally{ btn.disabled=false; }
}"""


def render_html(p1_only: bool = False) -> str:
    return (_TEMPLATE
            .replace("__EXTRA_NAV__", "" if p1_only else _EXTRA_NAV)
            .replace("__EXTRA_PAGES__", "" if p1_only else _EXTRA_PAGES)
            .replace("__EXTRA_JS__", "" if p1_only else _EXTRA_JS)
            .replace("__FOOTER__",
                     "P1: index + sync + Overview & Files (Q&A ve üretim kapalı)."
                     if p1_only else
                     "IoC: P1 (Overview + Files) · P2 (Ask & Retrieve) · P3 (Patch Loop)."))


HTML = render_html(p1_only=False)
P1_HTML = render_html(p1_only=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # erişim gürültüsünü kapat
        pass

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        qs = parse_qs(u.query)
        svc = self.server.svc
        if p == "/":
            self._send(200, "text/html; charset=utf-8", P1_HTML.encode())
        elif p in ("/status", "/api/status"):
            self._send(200, "application/json", json.dumps(svc.status()).encode())
        elif p in ("/files", "/api/files"):
            st = svc.status()
            body = {"target": st["target"], "files": st["files"]}
            self._send(200, "application/json", json.dumps(body).encode())
        elif p in ("/file", "/api/file"):
            rel = (qs.get("path") or [""])[0]
            try:
                content = svc.read_file(rel)
            except ValueError as exc:
                self._send(400, "application/json", json.dumps({"detail": str(exc)}).encode())
                return
            self._send(200, "application/json",
                       json.dumps({"path": rel, "content": content}).encode())
        elif p in ("/chunks", "/api/chunks"):
            rel = (qs.get("path") or [None])[0]
            try:
                page = int((qs.get("page") or ["1"])[0])
                size = int((qs.get("size") or ["20"])[0])
            except ValueError:
                page, size = 1, 20
            self._send(200, "application/json",
                       json.dumps(svc.list_chunks(page=page, size=size, path=rel)).encode())
        elif p in ("/events", "/api/events"):
            self._sse(svc)
        else:
            self._send(404, "text/plain", b"not found")

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _sse(self, svc):
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            last = 0
            ticks = 0
            while True:
                evs = svc.events_since(last)
                if evs:
                    for e in evs:
                        self.wfile.write(f"data: {json.dumps(e)}\n\n".encode())
                    self.wfile.flush()
                    last = evs[-1]["id"]
                    ticks = 0
                else:
                    ticks += 1
                    if ticks >= 25:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        ticks = 0
                time.sleep(0.4)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def serve(svc, port=8050, host="127.0.0.1"):
    from indexer import start_observer
    start_observer(svc.target, svc.dirty.set)
    svc.watch()
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.svc = svc
    print(f"Dashboard -> http://{host}:{port}  (Ctrl+C to quit)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("bye")
