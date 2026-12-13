import json
from playwright.sync_api import sync_playwright
import pathlib
ROOT=pathlib.Path(__file__).resolve().parent.parent
PAGE=(ROOT/'index.html').as_uri()
REMOTE=(ROOT/'remote.html').as_uri()
INIT = """
window.__posts=[];
window.PROMPTER_SERVER='http://fake.server';
window.__ws=[];window.__wsOut=[];
class FakeWS{constructor(u){this.url=u;this.readyState=0;__ws.push(this);setTimeout(()=>{this.readyState=1;this.onopen&&this.onopen()},10)}
 send(m){__wsOut.push(JSON.parse(m))}
 close(){this.readyState=3;this.onclose&&this.onclose()}
 recv(o){this.onmessage&&this.onmessage({data:JSON.stringify(o)})}}
window.WebSocket=FakeWS;
window.QRCode=function(el,o){el.innerHTML='<canvas></canvas>'};window.QRCode.CorrectLevel={M:0};
const _f=window.fetch;window.fetch=async(u,o)=>{__posts.push([String(u),o&&o.body]);return {ok:true,status:200,text:async()=>''}};
// fake speech recognition
window.__rec=null;
class FakeSR{constructor(){window.__rec=this;this.started=false}start(){this.started=true}stop(){this.started=false;setTimeout(()=>this.onend&&this.onend(),0)}
 say(t){const r=[{0:{transcript:t},isFinal:false,length:1}];r.length=1;this.onresult&&this.onresult({results:r,resultIndex:0})}}
window.webkitSpeechRecognition=FakeSR;window.SpeechRecognition=FakeSR;
"""
R=[]
def check(n,ok,info=''): R.append((n,bool(ok),info))
J=lambda pg,js: pg.evaluate(js)
TF="parseFloat((document.getElementById('text').style.transform.match(/-?[\\d.]+/)||[0])[0])"
SCRIPT="""# Вступление
Добрый день, друзья. Сегодня мы поедем на мыс Доброй Надежды. [пауза]

Это *самая* южная точка, о которой все слышали, хотя настоящая южная точка Африки находится дальше.

# Маршрут
Сначала мы проедем через Чепмен Пик, потом остановимся у пингвинов на пляже Боулдерс.

После обеда поднимемся к маяку и посмотрим на два океана сразу. Всем спасибо за внимание."""
with sync_playwright() as p:
    b=p.chromium.launch()
    ctx=b.new_context(viewport={'width':393,'height':852},has_touch=True); ctx.add_init_script(INIT)
    pg=ctx.new_page(); errs=[]; pg.on('pageerror',lambda e:errs.append(str(e)))
    pg.goto(PAGE); pg.wait_for_timeout(300)

    # --- 3: scripts ---
    check('scripts: one script after migration', J(pg,"JSON.parse(localStorage.getItem('prompter-v1')).scripts.length")==1)
    pg.fill('#txt',SCRIPT); pg.wait_for_timeout(50)
    check('scripts: title from first line', pg.inner_text('#scTitle')=='Вступление', pg.inner_text('#scTitle'))
    check('scripts: word count ignores markup', pg.inner_text('#stat').startswith('53 слова'), pg.inner_text('#stat'))
    pg.click('#scBtn'); pg.wait_for_timeout(100)
    check('scripts: list opens', pg.is_visible('#sc') and J(pg,"document.querySelectorAll('#scList li').length")==1)
    pg.click('#scNew'); pg.wait_for_timeout(100)
    check('scripts: new is empty & current', pg.input_value('#txt')=='' and not pg.is_visible('#sc'))
    pg.fill('#txt','Второй сценарий текст'); pg.click('#scBtn'); pg.wait_for_timeout(100)
    check('scripts: list shows 2', J(pg,"document.querySelectorAll('#scList li').length")==2)
    check('scripts: count label', '2 сценария' in pg.inner_text('#scCount'), pg.inner_text('#scCount'))
    # duplicate second
    pg.click('#scList li.cur .ib:not(.del)'); pg.wait_for_timeout(100)
    check('scripts: duplicate adds one', J(pg,"document.querySelectorAll('#scList li').length")==3)
    # delete current (2 taps)
    pg.click('#scList li.cur .del'); pg.wait_for_timeout(50)
    check('scripts: delete asks to confirm', 'Удалить?' in pg.inner_text('#scList li.cur .del'))
    pg.click('#scList li.cur .del'); pg.wait_for_timeout(100)
    check('scripts: deleted', J(pg,"document.querySelectorAll('#scList li').length")==2)
    # switch to first script
    pg.click("#scList li .main:has-text('Вступление')"); pg.wait_for_timeout(100)
    check('scripts: switch loads text', pg.input_value('#txt').startswith('# Вступление'))
    pg.reload(); pg.wait_for_timeout(200)
    check('scripts: persist after reload', pg.input_value('#txt').startswith('# Вступление') and J(pg,"JSON.parse(localStorage.getItem('prompter-v1')).scripts.length")==2)

    # --- 5: markup & sections ---
    pg.click('#go'); pg.wait_for_timeout(200)
    check('markup: headings', J(pg,"document.querySelectorAll('#text h3').length")==2)
    check('markup: note styled', J(pg,"document.querySelector('#text .nt')?.textContent")=='пауза')
    check('markup: emphasis', J(pg,"document.querySelector('#text em')?.textContent")=='самая')
    check('markup: no raw brackets/asterisks', '[' not in J(pg,"document.getElementById('text').textContent") and '*' not in J(pg,"document.getElementById('text').textContent"))
    check('sections: button visible', pg.is_visible('#secBtn'))
    pg.click('#secBtn'); pg.wait_for_timeout(100)
    check('sections: list', J(pg,"[...document.querySelectorAll('#secList b')].map(b=>b.textContent).join('|')")=='Вступление|Маршрут')
    pg.click("#secList .main:has-text('Маршрут')"); pg.wait_for_timeout(100)
    check('sections: jump', abs(J(pg,TF)+J(pg,"[...document.querySelectorAll('#text h3')][1].offsetTop"))<2)

    # --- 6: focus ---
    pg.click('#focusBtn'); check('focus: overlays on', pg.is_visible('#dimT') and pg.is_visible('#dimB'))
    gy=J(pg,"parseFloat(document.getElementById('guide').style.top)"); bt=J(pg,"parseFloat(document.getElementById('dimB').style.top)"); th=J(pg,"parseFloat(document.getElementById('dimT').style.height)")
    check('focus: band around reading line', th<gy<bt, f'{th} {gy} {bt}')
    pg.click('#focusBtn'); check('focus: off', not pg.is_visible('#dimT'))

    # --- 9: font & line height ---
    pg.click('#tsBtn'); pg.wait_for_timeout(100)
    check('text settings: open', pg.is_visible('#ts'))
    pg.click("#fontOpt button:has-text('Узкий')")
    check('font: narrow applied', 'PT Sans Narrow' in J(pg,"document.getElementById('text').style.fontFamily"))
    lh0=J(pg,"document.getElementById('text').style.lineHeight"); pg.click('#lhPlus'); pg.click('#lhPlus')
    check('line height: +', J(pg,"document.getElementById('text').style.lineHeight")=='1.5' and pg.inner_text('#lhVal')=='1.5', f'{lh0} -> '+J(pg,"document.getElementById('text').style.lineHeight"))
    pg.click('#tsClose'); check('text settings: close', not pg.is_visible('#ts'))

    # --- 8: clicker keys ---
    pg.click('#top'); pg.keyboard.press('PageDown'); pg.wait_for_timeout(100)
    check('clicker: PageDown starts', pg.is_visible('#count'))
    pg.keyboard.press('PageDown'); pg.wait_for_timeout(100); check('clicker: PageDown cancels', not pg.is_visible('#count'))
    pg.mouse.move(200,300); pg.mouse.wheel(0,600); pg.wait_for_timeout(100); a=J(pg,TF)
    pg.keyboard.press('PageUp'); pg.wait_for_timeout(50); check('clicker: PageUp goes back', J(pg,TF)>a, f'{a}->{J(pg,TF)}')
    pg.keyboard.press('Home'); check('clicker: Home to top', J(pg,TF)==0)

    # --- 1: voice following ---
    pg.click('#micBtn'); pg.wait_for_timeout(50)
    check('voice: mode on', J(pg,"document.getElementById('prompt').classList.contains('voice')") and J(pg,"document.getElementById('micBtn').classList.contains('on')"))
    pg.click('#play'); pg.wait_for_timeout(100)
    check('voice: listening (no countdown)', J(pg,"__rec&&__rec.started") and J(pg,"document.getElementById('micBtn').classList.contains('rec')") and not pg.is_visible('#count'))
    check('voice: lang ru-RU', J(pg,"__rec.lang")=='ru-RU')
    J(pg,"__rec.say('добрый день друзья сегодня мы поедем')"); pg.wait_for_timeout(900)
    cw=J(pg,"document.querySelector('#text .w.cw')?.textContent")
    check('voice: current word highlighted', cw=='поедем', cw)
    J(pg,"__rec.say('проедем через Чепмен пик потом остановимся')"); pg.wait_for_timeout(1200)
    cw=J(pg,"document.querySelector('#text .w.cw')?.textContent"); y=J(pg,TF)
    tgt=J(pg,"document.querySelector('#text .w.cw').offsetTop")
    check('voice: jumps forward & scrolls to word', cw=='остановимся' and abs(-y-tgt)<30, f'{cw} pos {y} target {tgt}')
    J(pg,"__rec.say('бла бла непонятные слова')"); pg.wait_for_timeout(300)
    check('voice: ignores unrelated speech', J(pg,"document.querySelector('#text .w.cw')?.textContent")=='остановимся')
    J(pg,"__rec.say('пингвинов на пляже Боулдерс')"); pg.wait_for_timeout(200)
    check('voice: follows inflected words', J(pg,"document.querySelector('#text .w.cw')?.textContent").startswith('Боулдерс'))
    J(pg,"__rec.onend()"); pg.wait_for_timeout(50)
    check('voice: restarts when recognizer stops', J(pg,"__rec.started"))
    pg.mouse.click(200,200); pg.wait_for_timeout(100)
    check('voice: pause stops listening', not J(pg,"__rec.started") and not J(pg,"document.getElementById('micBtn').classList.contains('rec')"))
    pg.click('#micBtn'); check('voice: mode off', not J(pg,"document.getElementById('prompt').classList.contains('voice')"))

    # --- 7: status publishing ---
    J(pg,"__wsOut.length=0")
    J(pg,"__ws[__ws.length-1].recv({t:'cmd',c:'status'})"); pg.wait_for_timeout(100)
    check('status: not sent while no remote is connected', not [m for m in J(pg,"__wsOut") if m['t']=='status'])
    J(pg,"__ws[__ws.length-1].recv({t:'peers',prompters:1,remotes:1})"); pg.wait_for_timeout(100)
    sts=[m['d'] for m in J(pg,"__wsOut") if m['t']=='status']
    check('status: published when a remote joins', len(sts)>=1, str(J(pg,'__wsOut')))
    d=sts[-1] if sts else {}
    check('status: fields', all(k in d for k in ['st','s','z','pr','rem','t']) and d['t']=='Вступление', str(d))
    J(pg,"__wsOut.length=0"); J(pg,"__ws[__ws.length-1].recv({t:'cmd',c:'faster'})"); pg.wait_for_timeout(600)
    sts=[m['d'] for m in J(pg,"__wsOut") if m['t']=='status']
    check('status: sent after a command', sts and sts[-1]['s']==d['s']+1, str(sts))
    check('no JS errors', not errs, ';'.join(errs[:3]))

    # --- 2: offline assets present ---
    import os
    for f in ['manifest.webmanifest','sw.js','icon-192.png','icon-512.png','apple-touch-icon.png','remote-icon.png','favicon.png','remote-favicon.png','icon-192-round.png','config.js']:
        check('pwa: file '+f, os.path.exists(str(ROOT/f)))
    check('pwa: manifest linked', J(pg,"!!document.querySelector('link[rel=manifest]')") and J(pg,"!!document.querySelector('link[rel=apple-touch-icon]')"))
    ctx.close()

    # --- markup buttons in the editor ---
    c=b.new_context(viewport={'width':393,'height':852},has_touch=True); c.add_init_script(INIT); q=c.new_page(); ef=[]; q.on('pageerror',lambda e:ef.append(str(e)))
    q.goto(PAGE); q.wait_for_timeout(200)
    check('fmt: three buttons above text', J(q,"[...document.querySelectorAll('#fmt button')].map(b=>b.textContent.trim()).join('|')")=='#Раздел|Ремарка|Акцент' and J(q,"document.getElementById('fmt').getBoundingClientRect().bottom<=document.getElementById('txt').getBoundingClientRect().top"))
    check('fmt: buttons fit in one row on phone', len(set(J(q,"[...document.querySelectorAll('#fmt button')].map(b=>Math.round(b.getBoundingClientRect().top))")))==1)
    def setv(t,a,b2): J(q,f"(()=>{{const t=document.getElementById('txt');t.value={json.dumps(t)};t.dispatchEvent(new Event('input'));t.focus();t.setSelectionRange({a},{b2})}})()")
    val=lambda: q.input_value('#txt')
    sel=lambda: J(q,"[document.getElementById('txt').selectionStart,document.getElementById('txt').selectionEnd]")
    setv('Привет, это важный момент.',12,18); q.click('[data-f="acc"]')
    check('fmt: accent wraps selection', val()=='Привет, это *важный* момент.' and sel()==[13,19], val())
    check('fmt: change saved', 'Привет, это *важный*' in J(q,"JSON.parse(localStorage.getItem('prompter-v1')).scripts[0].text"))
    q.click('[data-f="acc"]')
    check('fmt: accent again removes it', val()=='Привет, это важный момент.', val())
    setv('Привет, это важный момент.',11,19); q.click('[data-f="note"]')
    check('fmt: note trims spaces around selection', val()=='Привет, это [важный] момент.', val())
    q.click('[data-f="note"]'); check('fmt: note again removes it', val()=='Привет, это важный момент.', val())
    setv('Привет, это важный момент.',3,3); q.click('[data-f="sec"]')
    check('fmt: section from cursor makes the line a heading', val()=='# Привет, это важный момент.', val())
    q.click('[data-f="sec"]'); check('fmt: section again removes it', val()=='Привет, это важный момент.', val())
    setv('Первая\nВторая\n\nТретья',2,10); q.click('[data-f="sec"]')
    check('fmt: section over several lines', val()=='# Первая\n# Вторая\n\nТретья', val())
    setv('раз\nдва',0,7); q.click('[data-f="note"]')
    check('fmt: note on each line of a multi-line selection', val()=='[раз]\n[два]', val())
    setv('текст ',6,6); q.click('[data-f="acc"]')
    check('fmt: no selection inserts pair with cursor inside', val()=='текст **' and sel()==[7,7], val())
    q.click('[data-f="acc"]'); check('fmt: pressing again removes the empty pair', val()=='текст ', val())
    setv('Привет, это важный момент.',12,18); q.click('[data-f="acc"]')
    q.keyboard.press('Control+z'); q.wait_for_timeout(50)
    check('fmt: undo works', val()=='Привет, это важный момент.', val())
    setv('# Начало\nПривет, это важный момент.',21,27); q.click('[data-f="acc"]'); q.click('#go'); q.wait_for_timeout(200)
    check('fmt: result renders as accent', J(q,"document.querySelector('#text em')?.textContent")=='важный')
    check('fmt: no JS errors', not ef, ';'.join(ef))
    c.close()

    # --- home-screen app: extra room at the top on phones ---
    c=b.new_context(viewport={'width':393,'height':852}); c.add_init_script(INIT+"Object.defineProperty(navigator,'standalone',{get:()=>true});"); q=c.new_page(); q.goto(PAGE); q.wait_for_timeout(150)
    pt=J(q,"parseFloat(getComputedStyle(document.getElementById('edit')).paddingTop)")
    check('app mode: more top padding in editor', J(q,"document.documentElement.classList.contains('app')") and pt==32, str(pt))
    q.goto(REMOTE+'#sfl-abc123def456'); q.wait_for_timeout(150)
    check('app mode: more top padding on remote', J(q,"parseFloat(getComputedStyle(document.querySelector('main')).paddingTop)")==30)
    c.close()
    c=b.new_context(viewport={'width':393,'height':852}); c.add_init_script(INIT); q=c.new_page(); q.goto(PAGE); q.wait_for_timeout(150)
    check('browser: top padding unchanged', J(q,"parseFloat(getComputedStyle(document.getElementById('edit')).paddingTop)")==16)
    c.close()

    # --- remote status display ---
    c=b.new_context(viewport={'width':393,'height':852}); c.add_init_script(INIT); q=c.new_page(); e3=[]; q.on('pageerror',lambda e:e3.append(str(e)))
    q.goto(REMOTE+'#sfl-abc123def456'); q.wait_for_timeout(200)
    check('remote: joins room on the server', J(q,"__wsOut.some(m=>m.t==='join'&&m.room==='sfl-abc123def456'&&m.role==='remote')"))
    J(q,"__ws[0].recv({t:'peers',prompters:0,remotes:1})"); q.wait_for_timeout(50)
    check('remote: says when prompter is offline', q.is_visible('#off') and q.inner_text('#stt')=='Не в сети')
    J(q,"__ws[0].recv({t:'peers',prompters:1,remotes:1})")
    J(q,"""__ws[0].recv({t:'status',d:{st:'play',v:0,s:6,z:9,pr:42,rem:95,t:'Мыс Доброй Надежды',at:Date.now()}})"""); q.wait_for_timeout(100)
    check('remote: shows state', q.inner_text('#stt')=='Идёт' and q.inner_text('#spd')=='6' and q.inner_text('#ttl')=='Мыс Доброй Надежды')
    check('remote: progress & remaining', J(q,"document.getElementById('pr').style.width")=='42%' and q.inner_text('#rem') in ('1:35','1:34'), q.inner_text('#rem'))
    check('remote: toggle shows pause while running', q.inner_text('#tgLbl')=='Пауза')
    J(q,"""__ws[0].recv({t:'status',d:{st:'voice',v:1,s:6,z:9,pr:10,rem:60,t:'x',at:Date.now()}})"""); q.wait_for_timeout(100)
    check('remote: voice mode shown, speed dimmed', q.inner_text('#stt')=='Слушает голос' and J(q,"document.querySelector('.spdb').classList.contains('dimmed')"))
    check('remote: no JS errors', not e3, ';'.join(e3))
    c.close()

    # --- layout widths with new buttons ---
    for w,h in [(320,568),(375,812),(393,852),(430,932),(768,1024),(820,1180),(1024,768),(1180,820),(1366,1024),(1360,900),(1512,861),(1600,900),(1920,1080)]:
        c=b.new_context(viewport={'width':w,'height':h}); c.add_init_script(INIT); q=c.new_page()
        q.goto(PAGE); q.wait_for_timeout(150); q.fill('#txt',SCRIPT); q.click('#go'); q.wait_for_timeout(150)
        ok=J(q,"[...document.querySelectorAll('.grp>div')].every(d=>d.scrollWidth<=d.clientWidth+1)")
        bs=J(q,"document.getElementById('play').offsetWidth"); bh=J(q,"document.getElementById('bar').offsetHeight")
        rows=J(q,"(()=>{const g=[...document.querySelectorAll('.grp')].map(x=>Math.round(x.getBoundingClientRect().top));return new Set(g).size})()")
        check(f'layout {w}: fits', ok and bs>=24, f'btn {bs} bar {bh} grp-rows {rows}')
        print(f'  {w}x{h}: btn {bs}px, bar {bh}px, group rows {rows}')
        c.close()
    # iPad 11" landscape (Air 1180, Pro 1194 / 1210): all three groups in one row, buttons >= 36px
    for w,h in [(1180,820),(1194,834),(1210,834)]:
        c=b.new_context(viewport={'width':w,'height':h},has_touch=True); c.add_init_script(INIT); q=c.new_page()
        q.goto(PAGE); q.wait_for_timeout(150); q.fill('#txt',SCRIPT); q.click('#go'); q.wait_for_timeout(150)
        ok=J(q,"[...document.querySelectorAll('.grp>div')].every(d=>d.scrollWidth<=d.clientWidth+1)")
        bs=J(q,"document.getElementById('play').offsetWidth")
        rows=J(q,"(()=>{const g=[...document.querySelectorAll('.grp')].map(x=>Math.round(x.getBoundingClientRect().top));return new Set(g).size})()")
        check(f'iPad {w}x{h}: one row', ok and rows==1 and bs>=36, f'btn {bs} rows {rows}')
        c.close()
    b.close()
fails=[r for r in R if not r[1]]
for n,ok,i in R: print(('OK  ' if ok else 'FAIL'),n,('— '+i if i and not ok else ''))
print(f'\n{len(R)-len(fails)}/{len(R)} passed')
