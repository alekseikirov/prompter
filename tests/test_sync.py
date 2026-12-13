# End-to-end: real server (server/index.js, in-memory store) + pages in Chromium.
# Needs: cd server && npm install
import pathlib, socket, subprocess, time, os, sys
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / 'index.html').as_uri()
REMOTE = (ROOT / 'remote.html').as_uri()

def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p

# PROMPTER_TEST_SERVER=https://… runs the same checks against another server (a test one: it logs in
# with PROMPTER_TEST_PASSWORD and writes test scripts into the owner's space)
SRV = os.environ.get('PROMPTER_TEST_SERVER', '').rstrip('/')
os.environ.setdefault('PROMPTER_TEST_PASSWORD', 'test-pass-123')
proc = None
if not SRV:
    PORT = free_port()
    SRV = f'http://localhost:{PORT}'
    env = dict(os.environ, PORT=str(PORT), OWNER_PASSWORD='test-pass-123'); env.pop('DATABASE_URL', None)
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

        PW = os.environ['PROMPTER_TEST_PASSWORD']
        def login(pg, pw=PW):
            pg.click('#syBtn'); pg.fill('#syPass', pw); pg.click('#syLogin')

        # ---------- device A: log in ----------
        ca, A = device(1180, 820)
        check('A: login button visible', A.is_visible('#syBtn') and A.inner_text('#syLbl') == 'Войти')
        A.fill('#txt', 'Сценарий А\nпервый текст')
        login(A, 'wrong')
        check('A: wrong password refused', wait(A, "document.getElementById('syMsg').textContent==='Неверный пароль'"), A.inner_text('#syMsg'))
        A.fill('#syPass', PW); A.click('#syLogin')
        check('A: logged in and synced', wait(A, "document.getElementById('syBtn').classList.contains('ok')") and A.is_visible('#syOffBtn') and not A.is_visible('#syPass'), A.inner_text('#syLbl'))
        check('A: device name prefilled', A.input_value('#syName') == 'Компьютер', A.input_value('#syName'))
        A.fill('#syName', 'iPad у камеры'); A.press('#syName', 'Tab')
        check('A: name saved', J(A, "JSON.parse(localStorage.getItem('prompter-sync')).name") == 'iPad у камеры')
        key = J(A, "JSON.parse(localStorage.getItem('prompter-sync')).key")
        A.click('#syClose')

        # ---------- device B: log in with the same password ----------
        cb, B = device()
        check('B: starts with sample only', len(titles(B)) == 1)
        login(B)
        check('B: joined the same space', wait(B, "document.getElementById('syBtn').classList.contains('ok')") and J(B, "JSON.parse(localStorage.getItem('prompter-sync')).key") == key)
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

        # ---------- device C logs in, then logs out ----------
        cc, C = device(820, 1180)
        login(C)
        check('C: logs in and gets scripts', wait(C, "document.getElementById('txt').value.includes('версия Б')", 5000))
        C.click('#syOffBtn'); C.click('#syOffBtn')
        check('C: logged out, scripts kept', not C.is_visible('#syOffBtn') and C.is_visible('#syPass') and 'версия Б' in C.input_value('#txt'))
        C.click('#syClose')
        A.fill('#txt', 'Сценарий А\nпосле выхода C')
        check('B: still receives', wait(B, "document.getElementById('txt').value.includes('после выхода')", 8000))
        C.wait_for_timeout(500)
        check('C: no longer receives', 'версия Б' in C.input_value('#txt'))
        cc.close()

        # ---------- remote: pick a prompter from the list ----------
        A.click('#go'); A.wait_for_timeout(300)
        Rm = cb.new_page()  # same phone as B: already logged in, no password needed
        Rm.on('pageerror', lambda e: errs.append(str(e)))
        Rm.goto(REMOTE)
        check('remote: shows list of prompters', wait(Rm, "document.querySelectorAll('#plist .pi').length===2", 5000), Rm.inner_text('#pick') if Rm.is_visible('#pick') else 'pick hidden')
        names_ = Rm.locator('#plist .pi span').all_inner_texts()
        check('remote: list has device names', sorted(names_) == ['iPad у камеры', 'Компьютер'], str(names_))
        check('remote: marks this phone', 'этот телефон' in Rm.locator('#plist .pi', has_text='Компьютер').inner_text())
        Rm.locator('#plist .pi', has_text='iPad у камеры').click()
        check('remote: control after choice', Rm.is_visible('#grid') and Rm.is_visible('#chg'))
        check('remote: gets status of chosen prompter', wait(Rm, "document.getElementById('ttl').textContent==='Сценарий А'", 5000), Rm.inner_text('#ttl'))
        check('prompter: remote shown as connected', wait(A, "document.getElementById('remoteBtn').classList.contains('on')"))
        check('prompter: green dot on remote button', J(A, "document.getElementById('remoteBtn').classList.contains('live') && getComputedStyle(document.getElementById('remoteBtn'),'::after').backgroundColor==='rgb(26, 127, 55)'"))
        check('prompter: toast "Пульт подключён"', A.inner_text('#toast') == 'Пульт подключён' and not J(A, "document.getElementById('toast').classList.contains('off')"), A.inner_text('#toast'))
        sp = int(A.inner_text('#v-speed'))
        Rm.click('[data-c="faster"]')
        check('remote: faster reaches chosen prompter', wait(A, f"document.getElementById('v-speed').textContent==='{min(15, sp + 1)}'"))
        check('remote: pill says connected to chosen prompter', wait(Rm, "document.getElementById('chgT').textContent==='Подключён iPad у камеры'"), Rm.inner_text('#chgT'))
        Rm.click('#toggle')
        check('remote: toggle starts prompter', wait(A, "!document.getElementById('count').classList.contains('hide')||document.getElementById('play').innerHTML.includes('rect')"))
        Rm.click('#toggle'); A.wait_for_timeout(200)
        Rm.click('#chg')
        check('remote: "Сменить" shows list with current marked', Rm.is_visible('#pick') and 'подключён' in Rm.locator('#plist .pi.cur').inner_text())
        Rm.close()
        check('prompter: dot gone when remote closes', wait(A, "!document.getElementById('remoteBtn').classList.contains('live')", 5000))
        check('prompter: toast "Пульт отключился"', wait(A, "document.getElementById('toast').textContent==='Пульт отключился'", 3000))
        Rm = cb.new_page(); Rm.on('pageerror', lambda e: errs.append(str(e))); Rm.goto(REMOTE)
        check('remote: reopened goes straight to last choice', wait(Rm, "!document.getElementById('grid').classList.contains('hide')&&document.getElementById('ttl').textContent==='Сценарий А'", 5000))
        B.close()
        check('remote: list updates when a prompter closes', wait(Rm, "(document.getElementById('chg').click(),document.querySelectorAll('#plist .pi').length===1)", 5000))
        Rm.locator('#plist .pi').first.click()

        # ---------- remote on a phone that is not logged in ----------
        cd_ = b.new_context(viewport={'width': 393, 'height': 852}); cd_.add_init_script(INIT); D = cd_.new_page()
        D.on('pageerror', lambda e: errs.append(str(e)))
        D.goto(REMOTE); D.wait_for_timeout(200)
        check('remote D: asks for password', D.is_visible('#pw') and not D.is_visible('#grid'))
        D.fill('#pw', 'nope'); D.click('#lgBtn')
        check('remote D: wrong password refused', wait(D, "document.getElementById('lgMsg').textContent==='Неверный пароль'"))
        D.fill('#pw', PW); D.click('#lgBtn')
        check('remote D: only one prompter open -> connects by itself', wait(D, "!document.getElementById('grid').classList.contains('hide')&&document.getElementById('ttl').textContent==='Сценарий А'", 5000))
        sp = int(A.inner_text('#v-speed'))
        D.click('[data-c="slower"]')
        check('remote D: command works', wait(A, f"document.getElementById('v-speed').textContent==='{max(1, sp - 1)}'"))
        check('remote D: login also logs in Prompter on that phone', J(D, "JSON.parse(localStorage.getItem('prompter-sync')).key") == key)
        P2 = cd_.new_page(); P2.on('pageerror', lambda e: errs.append(str(e))); P2.goto(PAGE)
        check('Prompter on remote D phone: synced without password', wait(P2, "document.getElementById('txt').value.includes('после выхода')", 6000))
        P2.close()

        # ---------- old QR link to a room still works ----------
        topic = J(A, "localStorage.getItem('prompter-topic')")
        ce = b.new_context(viewport={'width': 393, 'height': 852}); ce.add_init_script(INIT); E = ce.new_page()
        E.on('pageerror', lambda e: errs.append(str(e)))
        E.goto(REMOTE + '#' + topic)
        check('remote by QR link: control without login', wait(E, "document.getElementById('ttl').textContent==='Сценарий А'", 5000) and not E.is_visible('#pw'))
        check('remote by QR link: name comes with status', wait(E, "document.getElementById('chgT').textContent==='Подключён iPad у камеры'"), E.inner_text('#chgT'))

        ca.close()
        check('remote: prompter closed -> offline hint', wait(E, "!document.getElementById('off').classList.contains('hide')&&document.getElementById('stt').textContent==='Не в сети'", 5000))
        E.click('[data-c="top"]')
        check('remote by QR link: pill shows prompter offline', wait(E, "document.getElementById('chgT').textContent==='iPad у камеры не в сети'&&document.getElementById('chg').classList.contains('err')"), E.inner_text('#chgT'))

        check('no JS errors', not errs, '; '.join(errs[:3]))
        b.close()
finally:
    if proc: proc.terminate()

fails = [r for r in R if not r[1]]
for n, ok, info in R:
    print(('OK  ' if ok else 'FAIL'), n, ('— ' + info if info and not ok else ''))
print(f'\n{len(R)-len(fails)}/{len(R)} passed')
sys.exit(1 if fails else 0)
