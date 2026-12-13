# End-to-end: real server (server/index.js, in-memory store) + pages in Chromium.
# Needs: cd server && npm install
import pathlib, socket, subprocess, time, os, sys
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / 'index.html').as_uri()
REMOTE = (ROOT / 'remote.html').as_uri()

def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p

# PROMPTER_TEST_SERVER=https://… runs the same checks against a deployed server
SRV = os.environ.get('PROMPTER_TEST_SERVER', '').rstrip('/')
proc = None
if not SRV:
    PORT = free_port()
    SRV = f'http://localhost:{PORT}'
    env = dict(os.environ, PORT=str(PORT)); env.pop('DATABASE_URL', None)
    proc = subprocess.Popen(['node', str(ROOT / 'server' / 'index.js')], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(50):
        try: socket.create_connection(('127.0.0.1', PORT), timeout=0.2).close(); break
        except OSError: time.sleep(0.1)

INIT = f"""
window.PROMPTER_SERVER='{SRV}';
window.QRCode=function(el,o){{el.innerHTML='<canvas width=10 height=10></canvas>';el.dataset.text=o.text}};
window.QRCode.CorrectLevel={{M:0}};
"""

R = []
def check(n, ok, info=''): R.append((n, bool(ok), info))
def J(pg, js): return pg.evaluate(js)

def wait(pg, js, ms=5000):
    end = time.time() + ms / 1000
    while time.time() < end:
        if pg.evaluate(js): return True
        pg.wait_for_timeout(50)
    return False

def titles(pg): return sorted(J(pg, "JSON.parse(localStorage.getItem('prompter-v1')).scripts.map(s=>s.text.split('\\n')[0])"))

try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        errs = []
        def device(w=393, h=852):
            c = b.new_context(viewport={'width': w, 'height': h}); c.add_init_script(INIT)
            pg = c.new_page()
            pg.on('pageerror', lambda e: errs.append(str(e)))
            pg.goto(PAGE); pg.wait_for_timeout(300)
            return c, pg

        # ---------- device A: turn sync on ----------
        ca, A = device(1180, 820)
        check('A: sync button visible', A.is_visible('#syBtn') and A.inner_text('#syLbl') == 'Синхронизация')
        A.fill('#txt', 'Сценарий А\nпервый текст')
        A.click('#syBtn'); check('A: sheet opens, off state', A.is_visible('#syEnable') and not A.is_visible('#syOffBtn'))
        A.click('#syEnable')
        check('A: pair code shown', wait(A, "/^\\d{3} \\d{3}$/.test(document.getElementById('syPair').textContent)"), A.inner_text('#syPair'))
        check('A: QR has #sync= link', '#sync=' in J(A, "document.getElementById('syQr').dataset.text||''"))
        check('A: synced', wait(A, "document.getElementById('syBtn').classList.contains('ok')"), A.inner_text('#syLbl'))
        code = A.inner_text('#syPair').replace(' ', '')
        key = J(A, "JSON.parse(localStorage.getItem('prompter-sync')).key")
        A.click('#syClose')

        # ---------- device B: join by code ----------
        cb, B = device()
        check('B: starts with sample only', len(titles(B)) == 1)
        B.click('#syBtn'); B.fill('#syCode', '000000'); B.click('#syJoin')
        check('B: wrong code refused', wait(B, "document.getElementById('syMsg').classList.contains('err')"), B.inner_text('#syMsg'))
        B.fill('#syCode', code)
        check('B: code input formatted', B.input_value('#syCode') == code[:3] + ' ' + code[3:], B.input_value('#syCode'))
        B.click('#syJoin')
        check('B: joined', wait(B, "document.getElementById('syBtn').classList.contains('ok')") and B.is_visible('#syOffBtn'))
        check('B: got A script, sample dropped', wait(B, "JSON.parse(localStorage.getItem('prompter-v1')).scripts.length===1") and titles(B) == ['Сценарий А'], str(titles(B)))
        check('B: editor shows it', 'первый текст' in B.input_value('#txt'))
        B.click('#syClose')

        # ---------- live edits both ways ----------
        A.fill('#txt', 'Сценарий А\nвторой текст')
        check('A -> B: edit arrives live', wait(B, "document.getElementById('txt').value.includes('второй текст')", 6000))
        B.click('#scBtn'); B.click('#scNew'); B.fill('#txt', 'Сценарий Б\nс телефона')
        check('B -> A: new script arrives', wait(A, "JSON.parse(localStorage.getItem('prompter-v1')).scripts.length===2", 6000), str(titles(A)))
        check('A: editor keeps its own script', 'второй текст' in A.input_value('#txt'))
        check('A: script list title count', '2 сценария' in A.inner_text('#scCount'))

        # delete on B -> gone on A
        B.click('#scBtn')
        B.locator('#scList li', has_text='Сценарий Б').locator('.del').click()
        B.locator('#scList li', has_text='Сценарий Б').locator('.del').click()
        B.click('#scClose')
        check('B -> A: deletion arrives', wait(A, "JSON.parse(localStorage.getItem('prompter-v1')).scripts.length===1", 6000), str(titles(A)))

        # ---------- offline keeps working, catches up later ----------
        cb.set_offline(True); B.evaluate("dispatchEvent(new Event('offline'))")
        B.fill('#txt', 'Сценарий А\nправка без сети')
        B.wait_for_timeout(1800)
        check('B offline: shows offline, edit kept locally', B.inner_text('#syLbl').startswith('Нет сети') and 'без сети' in B.input_value('#txt'), B.inner_text('#syLbl'))
        B.reload(); B.wait_for_timeout(300)
        check('B offline: edit survives reload', 'без сети' in B.input_value('#txt'))
        check('B offline: still marked unsent', J(B, "Object.keys(JSON.parse(localStorage.getItem('prompter-sync')).dirty).length") == 1)
        cb.set_offline(False); B.evaluate("dispatchEvent(new Event('online'))")
        check('B back online: A gets the offline edit', wait(A, "document.getElementById('txt').value.includes('без сети')", 8000))

        # ---------- conflict: later edit wins ----------
        ca.set_offline(True); A.evaluate("dispatchEvent(new Event('offline'))")
        A.fill('#txt', 'Сценарий А\nверсия А (раньше)')
        A.wait_for_timeout(100)
        B.fill('#txt', 'Сценарий А\nверсия Б (позже)')
        B.wait_for_timeout(2000)
        ca.set_offline(False); A.evaluate("dispatchEvent(new Event('online'))")
        check('conflict: later edit wins on both', wait(A, "document.getElementById('txt').value.includes('версия Б')", 8000) and 'версия Б' in B.input_value('#txt'), A.input_value('#txt'))

        # ---------- device C joins by the QR link ----------
        cc = b.new_context(viewport={'width': 820, 'height': 1180}); cc.add_init_script(INIT); C = cc.new_page()
        C.on('pageerror', lambda e: errs.append(str(e)))
        C.goto(PAGE + '#sync=' + key); C.wait_for_timeout(300)
        check('C: QR link joins', wait(C, "document.getElementById('txt').value.includes('версия Б')", 5000))
        check('C: link removed from address', '#sync' not in C.url)

        # ---------- disconnect ----------
        C.click('#syBtn'); C.click('#syOffBtn'); C.click('#syOffBtn')
        check('C: disconnected, scripts kept', not C.is_visible('#syOffBtn') and C.is_visible('#syEnable') and 'версия Б' in C.input_value('#txt'))
        C.click('#syClose')
        A.fill('#txt', 'Сценарий А\nпосле отключения C')
        check('B: still receives', wait(B, "document.getElementById('txt').value.includes('после отключения')", 8000))
        C.wait_for_timeout(500)
        check('C: no longer receives', 'версия Б' in C.input_value('#txt'))

        # ---------- remote over WebSocket, end to end ----------
        topic = J(A, "localStorage.getItem('prompter-topic')")
        A.click('#go'); A.wait_for_timeout(300)
        cr = b.new_context(viewport={'width': 393, 'height': 852}); cr.add_init_script(INIT); Rm = cr.new_page()
        Rm.on('pageerror', lambda e: errs.append(str(e)))
        Rm.goto(REMOTE + '#' + topic)
        check('remote: gets status on open', wait(Rm, "document.getElementById('ttl').textContent==='Сценарий А'", 5000), Rm.inner_text('#ttl'))
        check('prompter: remote shown as connected', wait(A, "document.getElementById('remoteBtn').classList.contains('on')"))
        sp = int(A.inner_text('#v-speed'))
        Rm.click('[data-c="faster"]')
        check('remote: faster reaches prompter', wait(A, f"document.getElementById('v-speed').textContent==='{min(15, sp + 1)}'"))
        check('remote: delivery confirmed', wait(Rm, "document.getElementById('st').textContent.startsWith('✓')"), Rm.inner_text('#st'))
        check('remote: status shows new speed', wait(Rm, f"document.getElementById('spd').textContent==='{min(15, sp + 1)}'"))
        Rm.click('#toggle')
        check('remote: toggle starts prompter', wait(A, "!document.getElementById('count').classList.contains('hide')||document.getElementById('play').innerHTML.includes('rect')"))
        check('remote: shows running', wait(Rm, "['Отсчёт','Идёт'].includes(document.getElementById('stt').textContent)"), Rm.inner_text('#stt'))
        Rm.click('#toggle'); A.wait_for_timeout(200)
        ca.close()
        check('remote: prompter closed -> offline hint', wait(Rm, "!document.getElementById('off').classList.contains('hide')&&document.getElementById('stt').textContent==='Не в сети'", 5000))
        Rm.click('[data-c="top"]')
        check('remote: command without prompter -> says so', wait(Rm, "document.getElementById('st').textContent==='Prompter не в сети'"), Rm.inner_text('#st'))

        check('no JS errors', not errs, '; '.join(errs[:3]))
        b.close()
finally:
    if proc: proc.terminate()

fails = [r for r in R if not r[1]]
for n, ok, info in R:
    print(('OK  ' if ok else 'FAIL'), n, ('— ' + info if info and not ok else ''))
print(f'\n{len(R)-len(fails)}/{len(R)} passed')
sys.exit(1 if fails else 0)
