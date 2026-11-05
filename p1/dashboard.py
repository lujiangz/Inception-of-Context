"""P1 dashboard: Overview sekmesi — chunk sayısı, hedef dizin, modeller, dosya-başına chunk,
watcher canlı aktivite akışı (SSE). Yalnızca stdlib; harici servis yok."""
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>IoC Dashboard</title>
<style>
 body{font:14px/1.45 -apple-system,sans-serif;margin:0;background:#0f1115;color:#dcdfe4}
 header{padding:14px 24px;border-bottom:1px solid #2a2e35;display:flex;gap:32px;align-items:baseline}
 h1{font-size:16px;margin:0} h3{margin:16px 0 8px} .muted{color:#8a929e;font-size:12px}
 nav{display:flex;gap:4px} nav a{padding:8px 16px;color:#8a929e;text-decoration:none;cursor:pointer}
 nav a.on{color:#fff;border-bottom:2px solid #4f8cff} nav a[data-off]{cursor:not-allowed}
 main{display:flex;gap:24px;padding:24px;max-width:1100px;margin:0 auto}
 .page{width:100%} .page .wrap{display:flex;gap:24px}
 .card{background:#171a20;border:1px solid #2a2e35;border-radius:8px;padding:16px}
 .left{flex:2;min-width:0} .right{flex:1;min-width:0}
 table{width:100%;border-collapse:collapse;font-size:13px}
 td,th{padding:6px 8px;border-bottom:1px solid #262a31;text-align:left}
 .num{color:#4f8cff;font-weight:600}
 ul#stream,ul#sources{max-height:360px;overflow:auto;margin:0;padding-left:18px;font-size:12px;list-style:none}
 #stream li,#sources li{padding:4px 0;border-bottom:1px solid #1e2127}
 .t{color:#8a929e;margin-right:8px} .tag{display:inline-block;min-width:64px}
 .tag.indexed,.tag.updated{color:#4f8cff} .tag.deleted{color:#ff6b6b}
 .grids{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin-bottom:24px}
 .stat{background:#171a20;border:1px solid #2a2e35;border-radius:8px;padding:12px 16px}
 .stat b{font-size:16px;display:block}
 footer{color:#8a929e;font-size:12px;padding:0 24px 24px}
 textarea,input,button,select{font:inherit;background:#0f1115;color:#dcdfe4;
   border:1px solid #2a2e35;border-radius:6px}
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
</style></head><body>
<header><h1>IoC</h1>
 <nav>
  <a class="on" onclick="tab(0)">Overview</a>
  <a onclick="tab(1)">Ask &amp; Retrieve</a>
  <a onclick="tab(2)">Patch Loop</a>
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
 <div class="page" id="page2" style="display:none">
  <div class="wrap">
   <div class="left">
    <div class="card">
     <textarea id="q" placeholder="Soru yaz... ör: add adında bir fonksiyon var mı? / store.py dosyasında hangi fonksiyonlar var? / görev nasıl eklenir?"></textarea>
     <div style="display:flex;gap:12px;align-items:center;margin:10px 0 flex-wrap:wrap">
      <label class="muted">k = <input id="k" inputmode="numeric" value="5" size="2"></label>
      <label class="muted">dosya: <select id="qfile" style="padding:4px"><option value="">(tüm indeks)</option></select></label>
      <label class="muted"><input type="checkbox" id="only"> sadece retrieval (modele devretmeden)</label>
      <button onclick="runAsk()">Çalıştır</button>
     </div>
     <div id="out"></div>
    </div>
   </div>
   <div class="card right">
    <h3 style="margin-top:0">Not</h3>
    <span class="muted">İsim soruları ("X var mı?", "hangi fonksiyonlar var?") sembol
    tablosundan deterministik cevaplanır — modele devredilmez. Genel sorular retrieve-then-generate
    (RAG) ile locale model (Ollama) üzerinden cevaplanır; cevap yalnızca CONTEXT'te bulunan bilgidedir.</span>
   </div>
  </div>
 </div>
 <div class="page" id="page3" style="display:none">
  <div class="wrap">
   <div class="left">
    <div class="card">
     <textarea id="pintent" placeholder="Intent yaz... ör: TaskStore'a tüm görevleri silen clear() metodu ekle / app.py'ye --help bilgisi ekle"></textarea>
      <div style="margin:10px 0">
       <button id="pbtn" onclick="runPatch()">Patch Döngüsünü Çalıştır</button>
       <label class="muted" style="margin-left:12px"><input type="checkbox" id="pdry"> dry-run (diske dokunma, yalnız önizleme)</label>
       <div class="muted" style="margin-left:8px">üret → sanity → uygula → valide et → (başarısızsa) rollback; en fazla 3 deneme</div>
      </div>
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
 </div>
</main>
<footer>P1: index + sync + Overview. Ask &amp; Retrieve = P2 (FastAPI), Patch Loop = P3.</footer>
<script>
function tab(i){
  document.querySelectorAll('nav a').forEach((a,j)=>a.classList.toggle('on', j===i));
  const pages=['page1','page2','page3'];
  pages.forEach((id,j)=>{
    const el=document.getElementById(id);
    if(el) el.style.display = (j===i)?'block':'none';
  });
}
document.querySelectorAll('nav a').forEach((a,i)=>{
  if(!a.dataset.off) a.addEventListener('click',()=>tab(i));
});
fetch('/api/status').then(r=>r.json()).then(render).catch(()=>{});
setInterval(()=>fetch('/api/status').then(r=>r.json()).then(render).catch(()=>{}), 5000);
function render(st){
  const tile=(k,v)=>'<div class="stat"><span class="muted">'+k+'</span><b>'+v+'</b></div>';
  document.getElementById('stats').innerHTML =
    tile('indexed chunks', st.chunks) + tile('files', st.files.length) +
    tile('target', st.target) +
    tile('embedding', st.embedding_model.split(' ')[0]) + tile('LLM', st.llm_model);
  document.getElementById('files').innerHTML = st.files.map(x =>
    '<tr><td>'+x.path+'</td><td class="num">'+x.chunks+'</td></tr>').join('');
  const sel=document.getElementById('qfile');
  if(sel && sel.options.length!==st.files.length+1){
    sel.innerHTML='<option value="">(tüm indeks)</option>'+
      st.files.map(f=>'<option>'+f.path+'</option>').join('');
  }
}
const es = new EventSource('/api/events');
es.onmessage = m => { if (m.data) addEvent(JSON.parse(m.data)); };
function addEvent(e){
  const li = document.createElement('li');
  li.innerHTML = '<span class="t">'+e.t+'</span><span class="tag '+e.kind+'">'+e.kind+
    '</span>'+e.path+' <span class="muted">'+(e.detail||'')+'</span>';
  const ul = document.getElementById('stream'); ul.prepend(li);
  while (ul.children.length > 200) ul.lastChild.remove();
}
async function runAsk(){
  const intent=document.getElementById('q').value.trim(); if(!intent) return;
  const k=parseInt(document.getElementById('k').value||'5');
  const only=document.getElementById('only').checked;
  const file=document.getElementById('qfile').value||null;
  const out=document.getElementById('out');
  out.innerHTML='<span class="muted">'+(only?'retrieval çalışıyor...':'model düşünüyor (lokal, birkaç sn)...')+'</span>';
  try{
    const r=await fetch(only?'/api/context':'/api/ask',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({intent,k,file})});
    if(!r.ok){ out.innerHTML='<span class="tag deleted">'+(await r.text())+'</span>'; return; }
    const d=await r.json();
    const list=(d.results||d.sources||[]);
    const esc=s=>String(s).replace(/[<]/g,'&lt;');
    const sources=list.map((s,i)=>
      '<li><span class="num">#'+(i+1)+'</span> <span class="tag">'+esc(s.kind)+'</span>'+
      esc(s.path)+':'+s.start+
      '<span class="bar"><i style="width:'+Math.round((s.similarity||0)*100)+'%"></i></span>'+
      '<span class="muted">sim '+(+s.similarity||0).toFixed(2)+' · bm25 '+(+s.bm25||0).toFixed(2)+'</span>'+
      '<details><summary class="muted">chunk</summary><pre>'+esc(s.text)+'</pre></details></li>').join('');
    const badge=d.used_model? ('model: '+(d.model||'LLM'))
      : 'deterministic (sembol tablosu — model devre dışı)';
    out.innerHTML='<div class="ans"><span class="muted">'+badge+'</span></div>'+
      '<div class="ans">'+esc(d.answer||'')+'</div>'+
      (sources?'<h3>Sources (similarity order)</h3><ul id="sources">'+sources+'</ul>':'');
  }catch(e){ out.innerHTML='<span class="tag deleted">'+e+'</span>'; }
}
async function runPatch(){
  const intent=document.getElementById('pintent').value.trim(); if(!intent) return;
  const dry=document.getElementById('pdry').checked;
  const btn=document.getElementById('pbtn'); const out=document.getElementById('pout');
  btn.disabled=true;
  out.innerHTML='<span class="muted">'+(dry?'dry-run önizlemesi':'döngü çalışıyor: üret/uygula/valide')+
    ' (lokal model, sürebilir)...</span>';
  try{
    const r=await fetch('/api/patch',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({intent,dry_run:dry})});
    if(!r.ok){ out.innerHTML='<span class="tag deleted">'+(await r.text())+'</span>'; return; }
    const d=await r.json();
    const esc=s=>String(s==null?'':s).replace(/[<]/g,'&lt;');
    const step=(label,ok,text)=>'<li><b>'+label+':</b> <span class="tag '+(ok?'indexed':'deleted')+'">'+
      (ok?'OK':'FAIL')+'</span> '+(text?esc(text):'')+'</li>';
    const rows=d.attempts.map(a=>{
      const g=a.generation||{};
      return '<div class="card" style="margin:10px 0"><h4 style="margin:0 0 6px">Deneme '+a.n+
        ' <span class="muted">'+a.ms+'ms'+(a.rolled_back?' · rollback':'')+'</span></h4><ul>'+
        step('generation', g.ok, g.ok?(g.summary||'özet yok'):a.error)+
        (a.sanity? step('sanity', a.sanity.ok, a.sanity.ok?'':'('+a.sanity.reason+')'):'')+
        (a.apply? step('apply', a.apply.ok, a.apply.dry_run?'dry-run — diske yazılmadı':
          (a.apply.ok? 'dosyalar yazıldı (atomik)':(a.apply.error||''))):'')+
        (a.validation? step('validation', a.validation.ok, esc(a.validation.output).slice(0,400)):'')+
        '</ul></div>';
    }).join('');
    const colorize=df=>df.split('\\n').map(l=>{
      if(l.startsWith('---')||l.startsWith('+++')||l.startsWith('@@')) return '<span class="meta">'+esc(l)+'</span>';
      if(l.startsWith('+')) return '<span class="add">'+esc(l)+'</span>';
      if(l.startsWith('-')) return '<span class="del">'+esc(l)+'</span>';
      return esc(l);}).join('\\n');
    const diffs=(d.diffs||[]).map(x=>
      '<div class="card" style="margin:10px 0"><h4 style="margin:3px 0">'+esc(x.op)+' · '+esc(x.path)+'</h4>'+
      '<pre class="diff">'+colorize(x.diff||(x.op==='create'?'(yeni dosya)':x.diff))+'</pre></div>').join('');
    out.innerHTML='<div class="ans"><span class="muted">durum: </span><b>'+d.status+
      '</b> · model: '+d.model+'</div>'+rows+
      (diffs?'<h3>visual diff</h3>'+diffs:'')+
      '<h3>final patch (JSON)</h3><div class="ans"><pre>'+
      (d.final_patch?esc(JSON.stringify(d.final_patch,null,2)):'(yok — rollback yapıldı)')+'</pre></div>';
  }catch(e){ out.innerHTML='<span class="tag deleted">'+e+'</span>'; }
  finally{ btn.disabled=false; }
}
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # erişim gürültüsünü kapat
        pass

    def do_GET(self):
        p = urlparse(self.path).path
        svc = self.server.svc
        if p == "/":
            self._send(200, "text/html; charset=utf-8", HTML.encode())
        elif p == "/api/status":
            self._send(200, "application/json", json.dumps(svc.status()).encode())
        elif p == "/api/events":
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
            last = 0
            while True:
                evs = svc.events_since(last)
                if evs:
                    for e in evs:
                        self.wfile.write(f"data: {json.dumps(e)}\n\n".encode())
                    self.wfile.flush()
                    last = evs[-1]["id"]
                time.sleep(0.4)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def serve(svc, port=8050):
    from indexer import start_observer
    start_observer(svc.target, svc.dirty.set)
    svc.watch()
    httpd = ThreadingHTTPServer(("", port), Handler)
    httpd.svc = svc
    print(f"Dashboard -> http://localhost:{port}  (Ctrl+C to quit)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("bye")
