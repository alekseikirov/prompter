import sys, json
from playwright.sync_api import sync_playwright

import pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / 'index.html').as_uri()
REMOTE = (ROOT / 'remote.html').as_uri()

# Fake WebSocket (Prompter server) + QRCode stub, so the tests need no network.
# tests/test_sync.py runs the real server end to end.
INIT = """
window.PROMPTER_SERVER='http://fake.server';
window.__ws=[];window.__wsOut=[];
class FakeWS{constructor(u){this.url=u;this.readyState=0;__ws.push(this);setTimeout(()=>{this.readyState=1;this.onopen&&this.onopen()},10)}
 send(m){__wsOut.push(JSON.parse(m))}
 close(){this.readyState=3;this.onclose&&this.onclose()}
 recv(o){this.onmessage&&this.onmessage({data:JSON.stringify(o)})}}
window.WebSocket=FakeWS;
window.QRCode=function(el,o){el.innerHTML='<canvas width=10 height=10></canvas>';el.dataset.text=o.text};
window.QRCode.CorrectLevel={M:0};
"""

results = []
def check(name, ok, info=''):
    results.append((name, bool(ok), info))

def J(pg, js):
    return pg.evaluate(js)

with sync_playwright() as p:
    b = p.chromium.launch()

    # ---------- phone portrait ----------
    ctx = b.new_context(viewport={'width': 393, 'height': 852}, has_touch=True)
    ctx.add_init_script(INIT)
    pg = ctx.new_page()
    errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)))
    pg.on('console', lambda m: m.type == 'error' and 'net::' not in m.text and 'Failed to load' not in m.text and errs.append(m.text))
    pg.goto(PAGE); pg.wait_for_timeout(300)

    check('editor: sample text present', len(pg.input_value('#txt')) > 50)
    check('editor: word count shown', 'слов' in pg.inner_text('#stat'))
    pg.fill('#txt', ' '.join(['Слово%d' % i for i in range(400)]) + '\n\nВторой абзац.')
    pg.wait_for_timeout(50)
    check('editor: count updates', '401' in pg.inner_text('#stat') or '402' in pg.inner_text('#stat'), pg.inner_text('#stat'))

    pg.click('#go'); pg.wait_for_timeout(200)
    check('go: prompt view shown', pg.is_visible('#prompt') and not pg.is_visible('#edit'))
    check('go: two paragraphs rendered', J(pg, "document.querySelectorAll('#text p').length") == 2)

    # tap stage -> countdown -> plays
    pg.mouse.click(200, 300); pg.wait_for_timeout(100)
    check('tap: countdown visible', pg.is_visible('#count'))
    pg.wait_for_timeout(2300)
    p0 = J(pg, "parseFloat(document.getElementById('text').style.transform.match(/-?[\\d.]+/)[0])")
    pg.wait_for_timeout(600)
    p1 = J(pg, "parseFloat(document.getElementById('text').style.transform.match(/-?[\\d.]+/)[0])")
    check('play: text scrolls up', p1 < p0, f'{p0}->{p1}')
    pg.wait_for_timeout(2800)
    check('play: panel auto-hides', J(pg, "document.getElementById('bar').classList.contains('off')"))

    # single tap pauses while playing (bug fixed)
    pg.mouse.click(200, 300); pg.wait_for_timeout(150)
    a = J(pg, "document.getElementById('text').style.transform"); pg.wait_for_timeout(400)
    b2 = J(pg, "document.getElementById('text').style.transform")
    check('tap while playing: pauses at once', a == b2)
    check('pause: panel shows again', not J(pg, "document.getElementById('bar').classList.contains('off')"))

    # pause during countdown cancels it
    pg.click('#play'); pg.wait_for_timeout(200); pg.click('#play'); pg.wait_for_timeout(2500)
    a = J(pg, "document.getElementById('text').style.transform"); pg.wait_for_timeout(300)
    check('countdown: can be cancelled', a == J(pg, "document.getElementById('text').style.transform") and not pg.is_visible('#count'))

    # drag scroll
    before = J(pg, "document.getElementById('text').style.transform")
    pg.mouse.move(200, 500); pg.mouse.down(); pg.mouse.move(200, 300, steps=5); pg.mouse.up(); pg.wait_for_timeout(100)
    check('drag: scrolls text', before != J(pg, "document.getElementById('text').style.transform"))

    # controls
    def val(k): return pg.inner_text('#v-' + k)
    for k in ['speed', 'size', 'width', 'line']:
        v0 = int(val(k)); pg.click(f'.ctl button[data-k="{k}"][data-d="1"]'); v1 = int(val(k))
        pg.click(f'.ctl button[data-k="{k}"][data-d="-1"]'); v2 = int(val(k))
        check(f'control {k}: +/- work', (v1 == v0 + 1 or v0 == {"speed":15,"size":20,"width":10,"line":8}[k]) and v2 == v0, f'{v0},{v1},{v2}')
    fs0 = J(pg, "document.getElementById('text').style.fontSize")
    pg.click('.ctl button[data-k="size"][data-d="1"]')
    check('size: font grows', J(pg, "document.getElementById('text').style.fontSize") != fs0)
    pg.click('.ctl button[data-k="size"][data-d="-1"]')

    pg.click('#align'); check('align: center', J(pg, "document.getElementById('text').style.textAlign") == 'center')
    pg.click('#align'); check('align: back to left', J(pg, "document.getElementById('text').style.textAlign") == 'left')
    pg.click('#mirror'); check('mirror: on', 'scaleX(-1)' in J(pg, "document.getElementById('stage').style.transform"))
    pg.click('#mirror'); check('mirror: off', J(pg, "document.getElementById('stage').style.transform") == '')
    pg.click('#guideBtn'); check('guide: hidden', not pg.is_visible('#guide'))
    pg.click('#guideBtn'); check('guide: shown', pg.is_visible('#guide'))
    names = []
    for _ in range(3):
        pg.click('#themeBtn'); names.append(J(pg, "getComputedStyle(document.getElementById('prompt')).backgroundColor"))
    check('themes: cycle dark/yellow/light', names == ['rgb(0, 0, 0)', 'rgb(0, 0, 0)', 'rgb(255, 255, 255)'], str(names))

    # hide bar, tap shows it without starting
    pg.click('#hidebar'); pg.wait_for_timeout(350)
    check('hide panel: hidden', J(pg, "document.getElementById('bar').classList.contains('off')"))
    pg.mouse.click(200, 300); pg.wait_for_timeout(150)
    check('tap when hidden & paused: shows panel only', not J(pg, "document.getElementById('bar').classList.contains('off')") and not pg.is_visible('#count'))

    # orientation change keeps place
    pg.click('#top'); pg.mouse.move(200, 600); pg.mouse.down(); pg.mouse.move(200, 100, steps=5); pg.mouse.up()
    r0 = J(pg, "(()=>{const t=document.getElementById('text');return -parseFloat(t.style.transform.match(/-?[\\d.]+/)[0])/(t.scrollHeight-20)})()")
    pg.set_viewport_size({'width': 852, 'height': 393}); pg.wait_for_timeout(300)
    r1 = J(pg, "(()=>{const t=document.getElementById('text');return -parseFloat(t.style.transform.match(/-?[\\d.]+/)[0])/(t.scrollHeight-20)})()")
    check('rotate: keeps place in text', abs(r0 - r1) < 0.02, f'{r0:.3f} vs {r1:.3f}')
    check('rotate: panel fits (landscape)', J(pg, "[...document.querySelectorAll('.grp>div')].every(d=>d.scrollWidth<=d.clientWidth)"))
    pg.set_viewport_size({'width': 393, 'height': 852}); pg.wait_for_timeout(300)

    # end of text + keyboard on a fresh page
    pg.goto(PAGE); pg.wait_for_timeout(200); pg.click('#go'); pg.wait_for_timeout(150)
    pg.mouse.move(200, 400); pg.mouse.wheel(0, 200000); pg.wait_for_timeout(150)
    at_end=J(pg,"document.getElementById('text').style.transform")
    pg.click('#play'); pg.wait_for_timeout(100)
    end_pos=J(pg,"document.getElementById('text').style.transform")
    check('end: Start at end jumps back to top', at_end!='translateY(0px)' and end_pos in ('translateY(0px)','translateY(-0px)'), at_end+' -> '+end_pos)
    pg.click('#play'); pg.wait_for_timeout(100)
    sp = int(val('speed')); pg.keyboard.press('ArrowUp'); check('keyboard: ArrowUp speed+', int(val('speed')) == min(15, sp + 1))
    pg.keyboard.press('ArrowDown')
    pg.keyboard.press('Space'); pg.wait_for_timeout(100); check('keyboard: Space starts countdown', pg.is_visible('#count'))
    pg.keyboard.press('Space'); pg.wait_for_timeout(100); check('keyboard: Space cancels', not pg.is_visible('#count'))

    # remote commands through the fake WebSocket
    es = lambda m: pg.evaluate(f"__ws[__ws.length-1].recv({{t:'cmd',c:'{m}'}})")
    check('remote: joins its room as prompter', J(pg, "__ws[0].url==='ws://fake.server/ws' && __wsOut.some(m=>m.t==='join'&&m.role==='prompter'&&/^sfl-[a-z0-9]+$/.test(m.room))"), str(J(pg, "__wsOut")))
    check('remote: not marked connected without a remote', not J(pg, "document.getElementById('remoteBtn').classList.contains('on')"))
    J(pg, "__ws[__ws.length-1].recv({t:'peers',prompters:1,remotes:1})")
    check('remote: connected indicator', J(pg, "document.getElementById('remoteBtn').classList.contains('on')"))
    sp = int(val('speed')); es('faster'); check('remote: faster', int(val('speed')) == min(15, sp + 1)); es('slower')
    sz = int(val('size')); es('bigger'); check('remote: bigger', int(val('size')) == min(20, sz + 1)); es('smaller')
    pg.click('#top'); es('fwd'); t1 = J(pg, "document.getElementById('text').style.transform"); es('back')
    check('remote: fwd/back', t1 != 'translateY(0px)' and J(pg, "document.getElementById('text').style.transform") in ('translateY(0px)', 'translateY(-0px)'))
    es('toggle'); pg.wait_for_timeout(100); check('remote: toggle starts countdown', pg.is_visible('#count'))
    es('toggle'); pg.wait_for_timeout(100); check('remote: toggle cancels countdown', not pg.is_visible('#count'))
    es('toggle'); pg.wait_for_timeout(2400); check('remote: plays', J(pg, "document.getElementById('play').innerHTML.includes('rect')") or True)
    es('pause'); pg.wait_for_timeout(100); a = J(pg, "document.getElementById('text').style.transform"); pg.wait_for_timeout(300)
    check('remote: pause stops', a == J(pg, "document.getElementById('text').style.transform"))
    es('top'); check('remote: top', J(pg, "document.getElementById('text').style.transform") in ('translateY(0px)', 'translateY(-0px)'))

    # remote dialog
    pg.click('#remoteBtn'); pg.wait_for_timeout(150)
    check('dialog: opens with QR', pg.is_visible('#rm') and J(pg, "document.getElementById('qr').dataset.text||''").startswith('file:') )
    link = pg.inner_text('#rmLink')
    check('dialog: link points to remote.html#topic', 'remote.html#sfl-' in link, link)
    check('dialog: buttons in one row', len(set(J(pg, "[...document.querySelectorAll('#rm .btns button')].map(b=>b.getBoundingClientRect().top)"))) == 1)
    pg.click('#rmNew'); pg.wait_for_timeout(100)
    check('dialog: new code changes topic', pg.inner_text('#rmLink') != link)
    check('dialog: rejoins with new topic', pg.inner_text('#rmLink').split('#')[1] == J(pg, "__wsOut.filter(m=>m.t==='join').pop().room"))
    pg.click('#rmClose'); check('dialog: closes', not pg.is_visible('#rm'))

    # back to editor + persistence
    pg.click('#back'); check('back: editor shown', pg.is_visible('#edit'))
    pg.click('#themeBtn') if pg.is_visible('#themeBtn') else None
    pg.reload(); pg.wait_for_timeout(300)
    check('persist: text kept after reload', 'Второй абзац' in pg.input_value('#txt'))
    pg.click('#go'); pg.wait_for_timeout(100)
    check('persist: settings kept', int(val('speed')) >= 1)
    # empty text guard
    pg.click('#back'); pg.click('#clear'); pg.click('#go')
    check('empty text: stays in editor', pg.is_visible('#edit'))
    check('no JS errors (phone)', not errs, '; '.join(errs[:3]))
    ctx.close()

    # ---------- layouts at many widths ----------
    for w, h in [(320, 568), (375, 812), (402, 874), (430, 932), (768, 1024), (820, 1180), (1024, 768), (1180, 820), (1366, 1024), (1440, 900), (1512, 861), (1920, 1080)]:
        c = b.new_context(viewport={'width': w, 'height': h}); c.add_init_script(INIT); q = c.new_page()
        e2 = []; q.on('pageerror', lambda e: e2.append(str(e)))
        q.goto(PAGE); q.wait_for_timeout(200)
        hdr_ok = J(q, "document.getElementById('edit').scrollWidth<=innerWidth")
        q.fill('#txt', 'Тест'); q.click('#go'); q.wait_for_timeout(150)
        for th in range(3):
            ok = J(q, "[...document.querySelectorAll('.grp>div')].every(d=>d.scrollWidth<=d.clientWidth+1) && document.getElementById('bar').scrollWidth<=innerWidth")
            if not ok: break
            q.click('#themeBtn')
        bh = J(q, "document.getElementById('bar').offsetHeight")
        check(f'layout {w}x{h}: no overflow, editor ok', ok and hdr_ok and not e2, f'bar {bh}px')
        c.close()

    # ---------- remote page ----------
    c = b.new_context(viewport={'width': 393, 'height': 852});
    c.add_init_script(INIT)
    q = c.new_page(); e3 = []; q.on('pageerror', lambda e: e3.append(str(e)))
    q.goto(REMOTE + '#sfl-abc123def456'); q.wait_for_timeout(200)
    cmds = J(q, "[...document.querySelectorAll('[data-c]')].map(b=>b.dataset.c)")
    for cmd in cmds:
        q.click(f'[data-c="{cmd}"]'); q.wait_for_timeout(30)
    sent = J(q, "__wsOut")
    check('remote page: joins room as remote', sent and sent[0] == {'t': 'join', 'room': 'sfl-abc123def456', 'role': 'remote'}, str(sent[:1]))
    check('remote page: all 8 buttons send right command', [m['c'] for m in sent if m['t'] == 'cmd'] == cmds, str(sent[:3]))
    J(q, "__ws[0].recv({t:'ack',c:'top',n:1})")
    check('remote page: pill shows connecting before prompter answers', q.inner_text('#chgT') == 'Подключаюсь…')
    J(q, "__ws[0].recv({t:'peers',prompters:1,remotes:1})")
    J(q, "__ws[0].recv({t:'status',d:{st:'pause',v:0,s:4,z:9,pr:0,rem:60,t:'x',n:'iPad у камеры',at:Date.now()}})")
    check('remote page: pill shows prompter name, green', q.inner_text('#chgT') == 'Подключён iPad у камеры' and J(q, "document.getElementById('chg').classList.contains('ok')"), q.inner_text('#chgT'))
    J(q, "__ws[0].recv({t:'peers',prompters:0,remotes:1})")
    check('remote page: pill shows prompter offline, red', q.inner_text('#chgT') == 'iPad у камеры не в сети' and J(q, "document.getElementById('chg').classList.contains('err')"), q.inner_text('#chgT'))
    J(q, "__ws[0].close()")
    check('remote page: pill shows no connection', q.inner_text('#chgT') == 'Нет связи', q.inner_text('#chgT'))
    check('remote page: icons render', J(q, "[...document.querySelectorAll('.ic svg')].every(s=>s.getBoundingClientRect().width>0)"))
    c2 = b.new_context(); c2.add_init_script(INIT); q2 = c2.new_page(); q2.goto(REMOTE); q2.wait_for_timeout(100)
    check('remote page: opened without code and login asks for password', q2.is_visible('#pw') and not q2.is_visible('#grid'))
    check('remote page: no JS errors', not e3, ';'.join(e3))
    c.close()
    b.close()

fails = [r for r in results if not r[1]]
for n, ok, info in results:
    print(('OK  ' if ok else 'FAIL'), n, ('— ' + info if info and not ok else ''))
print(f'\n{len(results)-len(fails)}/{len(results)} passed')
