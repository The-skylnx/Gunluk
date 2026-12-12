"""Run with python -m unittest discover -s tests -v (Playwright + Chromium)."""
import json
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
from threading import Thread
import unittest

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
MAIN = 'gelisim_gunlugu_v6'
BACKUP = 'gelisim_gunlugu_silent_backup'
LEGACY = {'schemaVersion': 3, 'logs': [{'goalTitle': 'Ders', 'text': 'İlk not'}], 'habits': []}


class StaticFiles(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(StaticFiles, directory=ROOT))
        Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}/'
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(
            executable_path=os.getenv('CHROMIUM') or shutil.which('chromium'))

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.errors = []
        self.context = self.browser.new_context(
            service_workers='block', viewport={'width': 375, 'height': 760},
            is_mobile=True, has_touch=True, reduced_motion='reduce')
        self.context.route("https://**", lambda route: route.abort())
        self.page = self.context.new_page()
        self.page.on('pageerror', lambda exc: self.errors.append(str(exc)))
        self.page.set_default_timeout(5000)
        self.js = self.page.evaluate

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def start(self, data=None):
        if data:
            self.page.add_init_script(f"""if (!sessionStorage.seeded) {{
                Object.entries({json.dumps(data)}).forEach(([k,v]) => localStorage.setItem(k,v));
                sessionStorage.seeded = '1';
            }}""")
        self.page.goto(self.url)
        self.page.wait_for_function("typeof renderNow === 'function'")

    def restore(self, data):
        self.page.locator('#import-backup-file').set_input_files({
            'name': 'journal.json', 'mimeType': 'application/json',
            'buffer': json.dumps(data).encode()})
        self.page.wait_for_function("!document.getElementById('import-backup-file').value")


class Storage(BrowserTest):
    def test_legacy_backup_when_primary_is_corrupt(self):
        self.start({MAIN: '{', BACKUP: json.dumps({'state': LEGACY})})
        self.assertEqual(self.js("state.logs[0].area"), 'Ders')
        self.assertEqual(self.js("state.schemaVersion"), 6)
        self.assertTrue(self.js("saveState()"))
        self.assertTrue(self.js("localStorage.getItem(STORAGE_KEY) === JSON.stringify(JSON.parse(localStorage.getItem(BACKUP_KEY)).state)"))
        self.page.reload()
        self.assertEqual(self.js("state.logs[0].text"), 'İlk not')

    def test_invalid_records_are_preserved_until_explicit_recovery(self):
        self.start({MAIN: 'null', BACKUP: 'broken'})
        self.assertFalse(self.js("saveState()"))
        self.assertEqual(self.js("[localStorage.getItem(STORAGE_KEY),localStorage.getItem(BACKUP_KEY)]"), ['null', 'broken'])
        self.page.once('dialog', lambda dialog: dialog.accept())
        self.restore(LEGACY)
        self.assertEqual(self.js("state.logs[0].text"), 'İlk not')

    def test_invalid_cancelled_and_failed_import_do_not_replace_data(self):
        self.start({MAIN: json.dumps(LEGACY)})
        before = self.js("localStorage.getItem(STORAGE_KEY)")
        for bad in [None, [], {}, {'logs': [None]}, {'habits': [], 'level': 0},
                    {'logs': [{'text': 'a', 'dateKey': 'bad'}]}, {'logs': [], 'schemaVersion': 999},
                    {'logs': [], 'dailyXP': {'2026-01-01': 'not a number'}}]:
            self.restore(bad)
            self.assertIn('Geçersiz', self.page.locator('#toast').text_content())
        self.page.once('dialog', lambda dialog: dialog.dismiss())
        self.restore({'logs': [], 'habits': []})
        self.assertEqual(self.js("state.logs.length"), 1)
        self.js("() => { Storage.prototype.setItem = () => { throw new DOMException('QuotaExceededError') } }")
        self.page.once('dialog', lambda dialog: dialog.accept())
        self.restore({'logs': [], 'habits': []})
        self.assertIn('başarısız', self.page.locator('#storage-notice').inner_text())
        self.assertEqual(self.js("state.logs.length"), 1)
        self.assertEqual(self.js("localStorage.getItem(STORAGE_KEY)"), before)

    def test_newer_schema_is_never_downgraded_to_old_backup(self):
        future = json.dumps(dict(LEGACY, schemaVersion=7, newFeature='Korunacak'))
        self.start({MAIN: future, BACKUP: json.dumps({'state': LEGACY})})
        self.assertFalse(self.js('saveState()'))
        self.assertIn('güncelle', self.page.locator('#storage-notice').inner_text())
        self.assertEqual(self.js('localStorage.getItem(STORAGE_KEY)'), future)

    def test_stale_tab_cannot_overwrite_newer_storage(self):
        self.start({MAIN: json.dumps(LEGACY)})
        self.js("localStorage.setItem(STORAGE_KEY, JSON.stringify({logs:[{text:'Yeni'}],habits:[]}))")
        self.assertFalse(self.js("saveState()"))
        self.page.once('dialog', lambda dialog: dialog.accept())
        self.restore(LEGACY)
        self.assertEqual(self.js("JSON.parse(localStorage.getItem(STORAGE_KEY)).logs[0].text"), 'Yeni')

    def test_backup_is_text_and_export_omits_retired_key(self):
        self.start()
        self.page.once('dialog', lambda dialog: dialog.accept())
        self.restore({'state': {'logs': [{'text': '<i>metin</i>', 'mood': '<b>iyi</b>'}],
                                'geminiApiKey': 'test', 'habits': []}})
        self.page.wait_for_selector('.log-card')
        self.assertEqual(self.page.locator('.log-card b, .log-card i').count(), 0)
        self.assertIn('<b>iyi</b>', self.page.locator('.log-card').inner_text())
        with self.page.expect_download() as download:
            self.js("document.querySelector('#export-backup-btn').click()")
        exported = json.loads(download.value.path().read_text())
        self.assertNotIn('geminiApiKey', exported)
        self.assertEqual(exported['logs'][0]['text'], '<i>metin</i>')


class Sync(BrowserTest):
    def setUp(self):
        super().setUp()
        self.page.add_init_script("""{
          const auth = {
            currentUser: null, onAuthStateChanged(fn) { window.signIn = async uid => {
              auth.currentUser = uid ? {uid} : null;
              await fn(auth.currentUser);
            }},
            signOut: () => window.signIn(null)
          };
          window.remote = {};
          window.writes = [];
          window.callbacks = {};
          const db = {
            collection: () => ({doc: uid => ({
              uid, get: async () => {
                const saved = structuredClone(window.remote[uid]);
                return {exists: !!saved, data: () => saved};
              },
              onSnapshot: cb => { callbacks[uid] = cb; return () => {}; }
            })}),
            runTransaction: fn => fn({
              get: ref => ref.get(),
              set: (ref, data) => {
                if (window.failWrites) throw Error('offline');
                writes.push(ref.uid);
                remote[ref.uid] = structuredClone(data);
              }
            })
          };
          window.firebase = {apps:[{}], auth: () => auth, firestore: () => db};
        }""")

    def test_program_only_and_retired_fields(self):
        self.start({MAIN: json.dumps({'habits': [], 'logs': [], 'updatedAt': 200,
            'yksProgram': [{'day': 1, 'subject': 'Ders'}], 'geminiApiKey': 'local',
            'customAlarmData': 'a' * 960000, 'wrongNotes': [{'id': 'q', 'photoDataUrl': 'file'}]})})
        self.js("async () => { remote.a = {habits:[],logs:[],updatedAt:100}; await signIn('a') }")
        record = self.js('remote.a')
        self.assertEqual(record['yksProgram'][0]['subject'], 'Ders')
        self.assertEqual(record['wrongNotes'][0]['photoDataUrl'], '')
        for key in ['customAlarmData', 'geminiApiKey', 'localOwner']:
            self.assertNotIn(key, record)
        self.assertEqual(self.js("state.customAlarmData.length"), 960000)
        self.js("signIn('b')")
        self.assertIsNone(self.js("cloudUser"))
        self.assertEqual(self.js("writes"), ['a'])

    def test_remote_backup_and_stale_callback(self):
        self.start()
        self.js("""async () => {
            remote.a = {state:{logs:[{text:'Yeni'}],habits:[]}, updatedAt:100};
            await signIn('a');
            await signIn(null);
            callbacks.a({exists:true,metadata:{},data:()=>({updatedAt:200,logs:[],habits:[]})});
        }""")
        self.assertEqual(self.js("state.logs[0].text"), 'Yeni')
        self.assertEqual(self.js("JSON.parse(localStorage.getItem(BACKUP_KEY)).state.logs[0].text"), 'Yeni')

    def test_quota_failure_preserves_pending_note_during_sync_and_logout(self):
        self.start()
        self.js("signIn('a')")
        self.js("""() => {
            window.originalSet = Storage.prototype.setItem;
            Storage.prototype.setItem = () => {throw new DOMException('QuotaExceededError')};
            state.logs.push({text:'Sığmadı'});
            saveState();
            callbacks.a({exists:true,metadata:{},data:()=>({updatedAt:100,logs:[],habits:[]})});
        }""")
        self.page.on('dialog', lambda d: d.accept())
        self.js("document.getElementById('cloud-logout-btn').click()")
        self.page.wait_for_function("!document.getElementById('cloud-logout-btn').disabled")
        self.assertEqual(self.js('cloudUser.uid'), 'a')
        self.assertEqual(self.js('state.logs[0].text'), 'Sığmadı')
        self.assertEqual(self.js('writes'), [])
        self.assertTrue(self.js("() => { Storage.prototype.setItem = originalSet; return saveState() }"))
        self.assertTrue(self.js('syncToCloud()'))
        self.assertEqual(self.js('remote.a.logs[0].text'), 'Sığmadı')

    def test_logout_flushes_or_keeps_local_data(self):
        self.start()
        self.js("signIn('a')")
        self.js("() => { failWrites=true; state.logs.push({text:'Bekliyor'}); saveState(); }")
        self.page.on('dialog', lambda d: d.accept())
        self.js("document.getElementById('cloud-logout-btn').click()")
        self.page.wait_for_function("!document.getElementById('cloud-logout-btn').disabled")
        self.assertEqual(self.js("JSON.parse(localStorage.getItem(STORAGE_KEY)).logs.length"), 1)
        self.js("() => { failWrites=false; document.getElementById('cloud-logout-btn').click(); }")
        self.page.wait_for_function("!cloudUser")
        self.assertEqual(self.js("remote.a.logs[0].text"), 'Bekliyor')
        self.assertIsNone(self.js("localStorage.getItem(STORAGE_KEY)"))
        self.assertIsNone(self.js("localStorage.getItem(BACKUP_KEY)"))

    def test_reset_replaces_nested_fields_and_checks_server_version(self):
        self.start({MAIN: json.dumps(dict(LEGACY, updatedAt=100, topicStatus={'test': 'done'}))})
        self.js("signIn('a')")
        self.js("() => {remote.a.updatedAt = state.updatedAt + 1}")
        self.assertFalse(self.js("syncToCloud()"))
        self.page.once('dialog', lambda d: d.accept())
        self.js("document.querySelector('#reset-all-data-btn').click()")
        self.page.wait_for_function("remote.a.resetAt > 0")
        self.assertEqual(self.js("remote.a.topicStatus"), {})
        self.assertEqual(self.js("remote.a.logs"), [])
        self.assertNotIn('state', self.js("remote.a"))


class Progress(BrowserTest):
    def setUp(self):
        super().setUp()
        self.page.clock.install(time='2026-09-01T09:00:00Z')
        self.start()
        self.js("""() => {
          state.soundEnabled = false;
          state.habits = [{id:'a',title:'Ders',type:'timer',current:0,target:1,unit:'dk'},
            {id:'b',title:'Spor',type:'check',current:0,target:1,unit:'kez'}];
          state.yksProgram = [{id:'p',day:selectedYksDay,subject:'Ders',topic:'Konu'}];
          renderNow();
        }""")

    def test_pause_resume_and_delete(self):
        self.js("startHabitTimer(state.habits[0], 1)")
        self.page.clock.fast_forward(20000)
        self.js("startHabitTimer(state.habits[0], 1)")
        self.assertTrue(self.js("activeTimer.paused"))
        self.page.clock.fast_forward(60000)
        self.assertEqual(self.js("activeTimer.remainingSec"), 40)
        self.js("startHabitTimer(state.habits[0], 1)")
        self.page.clock.fast_forward(41000)
        self.assertTrue(self.js("state.habits[0].done"))
        earned = self.js("state.xp")
        self.js("""() => {state.habits[0].done = false; startHabitTimer(state.habits[0],1);
            openHabitDetailModal(state.habits[0]); document.getElementById('hm-del-btn').click();}""")
        self.page.clock.fast_forward(70000)
        self.assertIsNone(self.js('activeTimer'))
        self.assertEqual(self.js('state.xp'), earned)

    def test_toggle_rewards_once_and_updates_reflection(self):
        self.js("""() => {
          const click = selector => { document.querySelector(selector).click(); renderNow() };
          click('[data-yks-toggle]');
          click('.habit-row:last-child [data-act]');
          window.earned = state.xp;
          click('[data-yks-toggle]');
          click('[data-yks-toggle]');
          click('#done-habits-list [data-act]');
          click('#active-habits-list .habit-row:last-child [data-act]');
        }""")
        self.assertTrue(self.js("state.xp === earned && state.weeklyHabitCompletions === 1"))
        for text in ['önce', 'sonra']:
            self.js("""text => {document.querySelector('#refl-good').value = text;
              document.querySelector('#reflection-form').dispatchEvent(new Event('submit',{cancelable:true}))}""", text)
        self.assertEqual(self.js("state.reflections.map(r=>r.good)"), ['sonra'])

    def test_days_without_activity_consume_one_freeze(self):
        self.js("() => {markHabitCompleted(state.habits[1]); addXP(25);}")
        self.page.clock.fast_forward(86400000)
        self.js("refreshDay()")
        self.assertFalse(self.js("state.habits[1].done"))
        self.page.clock.fast_forward(86400000)
        self.js("refreshDay()")
        self.assertEqual(self.js("[state.streak, state.freezesLeft, state.habits[1].streak]"), [1, 0, 0])
        self.page.clock.fast_forward(86400000)
        self.js("refreshDay()")
        self.assertEqual(self.js("state.streak"), 0)

    def test_snooze_preserves_schedule_and_daily_xp(self):
        self.js("""() => {
          window.sent = [];
          sendAppNotification = title => sent.push(title);
          state.habits = [state.habits[1]];
          state.habits[0].reminder = istanbulTimeStr();
          checkDueReminders();
          document.querySelector('#reminder-snooze-btn').click();
        }""")
        self.page.clock.fast_forward(300000)
        self.js("checkDueReminders()")
        self.assertEqual(self.js("state.habits[0].reminder"), "12:00")
        self.assertEqual(self.js("sent.length"), 2)
        self.js("""() => {state.habits[0].done=true; state.dailyXP[istanbulDateKey()]=10;
          state.notifDailyTime=istanbulTimeStr(); checkDueReminders()}""")
        self.assertEqual(self.js("sent.length"), 2)


class Performance(BrowserTest):
    def test_late_catalog_retries_and_persists_choice(self):
        requests = []

        def catalog(route):
            requests.append(route.request.url)
            if len(requests) == 1:
                route.abort()
            else:
                route.continue_()

        self.page.route('**/universiteler.js', catalog)
        self.start()
        self.assertEqual(requests, [])
        self.js("openUniModal()")
        self.page.wait_for_function("!_uniScriptPromise")
        self.js("openUniModal()")
        self.page.wait_for_function("window.YOK_ALL_UNIS && !_uniScriptPromise")
        self.js("""() => {document.getElementById('uni-search').value='BOLU ABANT'; runUniSearch();
            document.querySelector('#uni-list [data-set-target]').click()}""")
        target = self.js("state.targetUniId")
        self.assertTrue(target.startswith('yok_'))
        self.page.reload()
        self.page.wait_for_function("document.getElementById('uni-sidebar-gap').textContent.includes('BOLU')")
        self.assertEqual(self.js('state.targetUniId'), target)
        self.assertEqual(len(requests), 3)

    def test_manual_targets_and_same_length_replacement(self):
        self.start()
        self.js("""() => {
            state.targetUniIds = ['cukurova_uzaktan'];
            document.querySelector('#u-name').value='Özel';
            document.querySelector('#u-dept').value='Yazılım';
            document.querySelector('#add-uni-form').dispatchEvent(new Event('submit',{cancelable:true}));
            renderNow();
        }""")
        self.assertEqual(self.js("state.targetUniIds.length"), 2)
        self.assertIn('Özel', self.page.locator('#uni-sidebar-gap').text_content())
        self.js("""() => {state.customUnis=[{...state.customUnis[0],name:'Son'}]; renderNow()}""")
        self.assertIn('Son', self.page.locator('#uni-sidebar-gap').text_content())

    def test_long_log_search_pagination_and_delete(self):
        self.start()
        self.js("""() => {
          state.logs = Array.from({length:1000}, (_,i) => ({
            text:i===777?'İstanbul':'Not '+i, area:'Ders', dateKey:istanbulDateKey(), xp:1
          }));
          renderNow();
          window.startCard = document.querySelector('#topics-body > div');
        }""")
        self.assertEqual(self.page.locator('.log-card').count(), 50)
        self.js("document.querySelector('#show-more-logs').click()")
        self.assertEqual(self.page.locator('.log-card').count(), 100)
        self.js("""() => {const input=document.querySelector('#search-input'); input.value='istanbul';
            input.dispatchEvent(new Event('input'))}""")
        self.page.wait_for_function("document.querySelectorAll('.log-card').length === 1")
        self.assertTrue(self.js("startCard.isConnected"))
        self.js("document.querySelector('.log-card [data-del]').click()")
        self.assertEqual(self.js("[state.logs.length,state.logs[777].text]"), [999, 'Not 778'])


class Offline(BrowserTest):
    def setUp(self):
        super().setUp()
        self.context.close()
        self.context = self.browser.new_context(service_workers='allow')
        self.context.route("https://**", lambda route: route.abort())
        self.page = self.context.new_page()
        self.page.on('pageerror', lambda exc: self.errors.append(str(exc)))
        self.page.set_default_timeout(10000)
        self.js = self.page.evaluate

    def test_install_does_not_reload_or_cache_outside_app(self):
        self.page.add_init_script("""{
          sessionStorage.loads = Number(sessionStorage.loads || 0) + 1;
        }""")
        self.start()
        self.js('navigator.serviceWorker.ready.then(() => true)')
        self.page.wait_for_function("!!navigator.serviceWorker.controller")
        self.assertEqual(self.js('sessionStorage.loads'), '1')
        self.js("""async () => {
          await caches.open('unrelated');
          await fetch('./cloudflare-worker.js');
          state.logs.push({text:'Çevrimdışı'}); saveState();
        }""")
        self.assertFalse(self.js("caches.match('./cloudflare-worker.js').then(Boolean)"))
        self.assertTrue(self.js("caches.match('./universiteler.js').then(Boolean)"))
        self.context.set_offline(True)
        self.page.goto(self.url + '?test=offline')
        self.assertEqual(self.js('state.logs[0].text'), 'Çevrimdışı')
        self.js('openUniModal()')
        self.page.wait_for_function("window.YOK_ALL_UNIS?.length > 1000")
        self.assertIn('unrelated', self.js('caches.keys()'))

    def test_update_waits_for_user_and_keeps_offline_resources(self):
        self.start()
        self.page.wait_for_function("!!navigator.serviceWorker.controller")
        self.js("""async () => {
          await caches.open('unrelated');
          await navigator.serviceWorker.register('./sw.js?test=update');
        }""")
        self.page.wait_for_selector('#sw-update-toast')
        with self.page.expect_navigation():
            self.page.locator('#sw-update-toast').click()
        self.assertIn('unrelated', self.js('caches.keys()'))
        self.assertTrue(self.js("caches.match('./index.html').then(Boolean)"))
        self.assertTrue(self.js("caches.match('./universiteler.js').then(Boolean)"))


class Layout(BrowserTest):
    def test_tabs_forms_and_long_text(self):
        self.start()
        self.js("""() => {
            const long = 'UzunBaşlık'.repeat(15);
            state.habits = [{id:'a',unit:'kilometre',title:long,type:'count',target:30,current:0}];
            state.logs = [{text:long,area:long,tags:[long],dateKey:istanbulDateKey(),xp:15}];
            state.profileName = long;
            state.yksProgram = [{subject:'Ders',day:selectedYksDay,topic:long}];
            state.tytExams = [{total:38,publisher:long,tr:19,mat:19,sos:0,fen:0}];
            renderNow();
            for (const id of ['add-habit-form','yks-add-form','tyt-form','alarm-panel','reflection-form',
                    'add-uni-form','uni-filters-panel']) document.getElementById(id).classList.remove('hidden');
            document.querySelectorAll('details').forEach(e => e.open=true);
            document.getElementById('toolbar-search-wrap').classList.add('mobile-open');
        }""")
        for width in [320, 375, 412, 600, 768, 1023, 1024, 1440]:
            self.page.set_viewport_size({'width':width,'height':725})
            self.page.wait_for_function("w => innerWidth===w", arg=width)
            for tab in ['bugun','program','konular','analiz','menu']:
                with self.subTest(width=width, tab=tab):
                    selector = f'[data-mbn="{tab}"]' if width < 1024 else f'[data-dtab="{tab}"]'
                    self.page.locator(selector).click()
                    self.page.wait_for_selector(selector+'[aria-current="page"]')
                    self.js("document.fonts.ready")
                    self.assertEqual(self.js("""() => [...document.querySelectorAll('.app-shell, .app-shell *:not(svg *)')]
                        .filter(e=>e.clientWidth && !e.matches('input,select,textarea') &&
                          getComputedStyle(e).textOverflow !== 'ellipsis' && e.scrollWidth>e.clientWidth+2)
                        .map(e=>e.id||e.className||e.tagName).slice(0,8)"""), [])
                    self.assertEqual(self.page.locator('#gamify-strip').is_visible(), tab == 'bugun')
                    self.assertEqual(self.page.locator('#add-habit-form').is_visible(), tab == 'bugun')
                    if tab == 'menu':
                        self.assertTrue(self.page.locator('#export-backup-btn').is_visible())
                        self.assertTrue(self.page.locator('#import-backup-btn').is_visible())
                    if tab == 'program':
                        self.assertTrue(self.page.locator('#focus-timer-card').is_visible())
        self.assertEqual(self.page.locator('#journal-section').count(), 1)

    def test_dialog_scroll_and_focus(self):
        self.start()
        self.js("""() => {
          state.habits=[{id:'a',type:'count',title:'Uzun'.repeat(33),current:0,target:4,unit:'kilometre'}];
          renderNow();
        }""")
        for width, height in [(320, 568), (667, 320)]:
            self.page.set_viewport_size({'width':width, 'height':height})
            self.page.locator('[data-more]').click()
            self.page.wait_for_selector('#hm-title')
            self.assertTrue(self.js("""() => {
              const card = document.querySelector('#habit-detail-modal > .stat-card');
              const rect = card.getBoundingClientRect();
              return rect.top >= 0 && rect.bottom <= innerHeight && card.scrollWidth <= card.clientWidth;
            }"""))
            self.page.keyboard.press('Escape')
            self.assertTrue(self.js("document.activeElement.matches('[data-more]')"))
            for dialog in ['auth-modal', 'uni-modal', 'tyt-chart-modal', 'duo-streak-modal']:
                self.js("""id => {
                    document.querySelector('#add-uni-form').classList.remove('hidden');
                    openModalEl(document.getElementById(id));
                }""", dialog)
                self.assertTrue(self.page.locator('#'+dialog+' > .stat-card').evaluate("""e =>
                    e.scrollWidth <= e.clientWidth && e.getBoundingClientRect().top>=0 &&
                    e.getBoundingClientRect().bottom <= innerHeight"""))
                self.page.keyboard.press('Escape')
                self.assertFalse(self.page.locator('#'+dialog).is_visible())
        self.js("showToast('Test')")
        self.assertTrue(self.js("document.querySelector('#toast').getBoundingClientRect().bottom < document.querySelector('#mobile-bottom-nav').getBoundingClientRect().top"))


class Habits(BrowserTest):
    def test_weekends_and_three_per_week(self):
        self.page.clock.install(time='2026-09-04T09:00:00Z')
        self.start()
        self.js("""() => {
            state.habits = ['weekdays','weekends','weekly3'].map(freq => ({
              id:freq, title:freq, freq, type:'check',current:0,target:1,reminder:'12:00'
            }));
            state.habits[2].completionWeek = isoWeekKey();
            state.habits[2].weekCount = 2;
            markHabitCompleted(state.habits[0]);
            markHabitCompleted(state.habits[2]);
            state.lastActiveDate = istanbulDateKey();
            saveState(); renderNow();
          }""")
        self.page.clock.fast_forward(86400000)
        self.js("() => {refreshDay(); checkDueReminders(); renderNow()}")
        self.assertEqual(self.page.locator('#active-habits-list .habit-title').all_text_contents(), ['weekends'])
        self.assertEqual(self.page.locator('#other-habits-list .habit-title').count(), 2)
        self.assertEqual(self.js('state.habits.map(h=>!!h.remindedDate)'), [False, True, False])
        self.page.clock.fast_forward(2 * 86400000)
        self.js("() => {refreshDay(); renderNow()}")
        self.assertEqual(self.page.locator('#active-habits-list .habit-title').all_text_contents(), ['weekdays', 'weekly3'])
        self.assertEqual(self.js('state.habits[0].streak'), 1)

    def test_icon_mood_and_note_survive_reload(self):
        self.start()
        self.page.locator('#log-form summary').click()
        self.page.locator('[data-mood="Orta"]').click()
        self.page.locator('#toggle-add-habit').click()
        self.page.locator('#habit-title').fill('Bir bölüm oku')
        self.page.locator('[data-icon="📚"]').click()
        self.page.locator('#add-habit-form button[type=submit]').click()
        self.page.locator('#log-text').fill('Bir bölüm okudum.')
        self.page.locator('#save-log-btn').click()
        self.page.wait_for_selector('.log-card')
        self.page.reload()
        self.assertEqual(self.js("[state.habits[0].icon,state.logs[0].mood]"), ['📚','Orta'])


class Exams(BrowserTest):
    def open_menu(self):
        self.page.locator('[data-mbn=menu]').click()

    def test_empty_chart_adds_exam_and_negative_points_stay_visible(self):
        self.start()
        self.open_menu()
        self.page.locator('#toggle-tyt-chart-btn').click()
        self.page.locator('.empty-tyt-cta').click()
        self.assertTrue(self.page.locator('#tyt-form').is_visible())
        self.page.locator('#tyt-tr-input').fill('-10')
        self.page.locator('#tyt-mat-input').fill('-8.25')
        self.page.locator('#tyt-form button[type=submit]').click()
        self.page.wait_for_selector('#tyt-history-details')
        self.page.reload()
        self.assertEqual(self.js('state.tytExams[0].total'), -18.25)
        self.open_menu()
        self.page.locator('#toggle-tyt-chart-btn').click()
        for mode in ['total', 'subjects']:
            self.page.locator('#tyt-chart-mode-' + mode).click()
            self.assertTrue(self.js("""() => [...document.querySelectorAll('#tyt-chart-svg-box circle')]
                .every(c => c.cy.baseVal.value >= 16 && c.cy.baseVal.value <= 124)"""))
        self.page.locator('#close-tyt-chart-btn').click()
        self.page.locator('#tyt-history-details summary').click()
        self.page.locator('[data-del-exam]').click()
        self.page.wait_for_selector('#tyt-history-details', state='hidden')
        self.assertEqual(self.page.locator('#tyt-history-list').text_content(), '')

    def test_ayt_legacy_fields_and_ydt_score_limits(self):
        exam = {'field':'Eski', 'total':32, 'p1':30, 'p2':2, 'publisher':'Eski yayın'}
        self.start({MAIN: json.dumps(dict(LEGACY, aytExams=[exam]))})
        self.open_menu()
        self.page.locator('#exam-mode-ayt').click()
        self.page.locator('#toggle-tyt-btn').click()
        first = self.page.locator('#ayt-p1-input')
        first.fill('41')
        self.assertFalse(first.evaluate('el => el.validity.valid'))
        self.page.locator('#ayt-p2-input').fill('50')
        self.page.locator('#ayt-field-select').select_option('DIL')
        self.assertFalse(self.page.locator('#ayt-p2-input').is_visible())
        first.fill('-20')
        self.assertTrue(first.evaluate('el => el.validity.valid'))
        first.fill('78.75')
        self.page.locator('#ayt-form button[type=submit]').click()
        self.page.wait_for_function('state.aytExams.length===2')
        self.page.reload()
        self.assertEqual(self.js("state.aytExams.map(x=>[x.field,x.total])"), [['DIL',78.75], ['Eski',32]])
        self.assertIn('YDT', self.page.locator('#ayt-breakdown').text_content())

    def test_topic_progress_persists_and_reward_is_unique(self):
        self.start()
        self.page.locator('[data-mbn=konular]').click()
        subject = self.page.locator('#topics-body select').first
        subject.select_option('done')
        self.page.wait_for_function('state.xp>0')
        points = self.js('state.xp')
        subject.select_option('review')
        subject.select_option('done')
        self.page.reload()
        self.assertEqual(self.js('state.xp'), points)
        self.assertEqual(subject.input_value(), 'done')
        self.assertIn('(1/', self.page.locator('#topics-progress-pill').text_content())


class Sound(BrowserTest):
    def test_backup_audio_stays_local_and_reuses_context(self):
        self.start({MAIN: json.dumps(dict(LEGACY, customAlarmData='https://example.org/sound.mp3'))})
        self.js("""() => {
            window.sources = [];
            window.contexts = 0;
            window.Audio = class {
                constructor(src) {sources.push(src)}
                play() {return Promise.resolve()}
                pause() {}
            };
            const NativeContext = window.AudioContext;
            window.AudioContext = class extends NativeContext {
                constructor() {super(); contexts++}
            };
            playAlarmSound('Deneme');
            playBuiltInTone('soft');
            playLevelUpSound();
            stopAlarmSound();
        }""")
        self.assertEqual(self.js('sources'), [])
        self.assertEqual(self.js('contexts'), 1)
        self.page.locator('#alarm-file-input').set_input_files({
            'name':'zil.wav', 'mimeType':'audio/wav', 'buffer':b'abc'})
        self.page.wait_for_function("state.customAlarmName==='zil.wav'")
        self.js("() => {playAlarmSound('Deneme'); stopAlarmSound()}")
        self.assertEqual(self.js('sources'), ['data:audio/wav;base64,YWJj'])
        self.js("() => {Storage.prototype.setItem = () => {throw Error('quota')}}")
        self.page.locator('#alarm-file-input').set_input_files({
            'name':'ikinci.wav', 'mimeType':'audio/wav', 'buffer':b'xyz'})
        self.page.wait_for_selector('#storage-notice')
        self.assertEqual(self.js('state.customAlarmName'), 'zil.wav')


class PhoneViewport(BrowserTest):
    def test_tall_phone_uses_readable_width_without_changing_tablet_or_pinch_zoom(self):
        self.page.add_init_script("""{
            Object.defineProperty(navigator,'standalone',{value:true});
            window.viewportRemoved = false;
            new MutationObserver(changes => {
                for (const change of changes) for (const node of change.removedNodes)
                    if (node.matches?.('meta[name=viewport]')) window.viewportRemoved = true;
            }).observe(document, {subtree:true,childList:true});
        }""")
        self.page.set_viewport_size({'width':900, 'height':1820})
        self.start({MAIN:json.dumps(dict(LEGACY,theme='dark'))})
        self.assertFalse(self.js('viewportRemoved'))
        meta = self.page.locator('meta[name=viewport]')
        self.assertEqual(meta.count(), 1)
        self.assertNotRegex(meta.get_attribute('content'), 'maximum-scale|user-scalable')
        for width, height in [(900,1820), (980,1900), (576,1164), (360,728), (768,1024), (900,1200), (1024,768)]:
            self.page.set_viewport_size({'width':width,'height':height})
            phone = height >= width * 1.72
            with self.subTest(width=width,height=height):
                self.page.wait_for_function('w => innerWidth===w',arg=width)
                self.js('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
                self.assertEqual(self.js('document.documentElement.hasAttribute("data-phone-layout")'), phone)
                self.assertEqual(self.js('document.documentElement.scrollWidth'), width)
                self.assertAlmostEqual(self.js('document.body.clientWidth'), min(410,width) if phone else width, delta=1)
                if width >= 1024:
                    continue
                for tab in ['bugun', 'program', 'konular', 'analiz', 'menu']:
                    nav = self.page.locator(f'[data-mbn={tab}]')
                    nav.click()
                    self.page.wait_for_selector(f'[data-mbn={tab}][aria-current=page]')
                    self.assertTrue(self.js("""() => {
                        const r = document.querySelector('#mobile-bottom-nav').getBoundingClientRect();
                        return Math.abs(r.bottom-innerHeight)<2 && Math.abs(r.width-innerWidth)<2 &&
                            document.querySelector('.app-shell').scrollWidth <= document.body.clientWidth + 1;
                    }"""))
                self.page.locator('[data-mbn=bugun]').click()
                if phone:
                    self.assertGreater(self.page.locator('#toggle-add-habit').bounding_box()['height']/width, .10)
                    self.assertFalse(self.page.locator('#top-streak-badge').is_visible())
                    self.assertTrue(self.js("""() => {
                        const e = document.querySelector('#topbar-streak-badge');
                        return e.getBoundingClientRect().width>0;
                    }"""))
        self.assertEqual(self.js('state.logs[0].text'), 'İlk not')

    def test_keyboard_resize_keeps_scale_and_dialog_in_view(self):
        self.page.set_viewport_size({'width':900, 'height':1820})
        self.start()
        self.page.locator('[data-mbn=menu]').click()
        self.page.locator('#open-auth-modal-btn').click()
        self.page.set_viewport_size({'width':900,'height':800})
        self.page.wait_for_function('innerHeight===800')
        self.assertLessEqual(self.js('document.body.clientWidth'),411)
        self.assertTrue(self.page.locator('#auth-modal > .stat-card').evaluate("""card =>
            card.scrollWidth <= card.clientWidth && card.getBoundingClientRect().top >= 0 &&
            card.getBoundingClientRect().bottom <= innerHeight"""))
        self.page.keyboard.press('Escape')
        self.page.set_viewport_size({'width':820,'height':400})
        self.page.wait_for_function('document.body.clientWidth===820')


class Readability(BrowserTest):
    def test_device_text_size_and_accessible_button_states(self):
        self.start({MAIN:json.dumps(dict(LEGACY, theme='dark'))})
        self.page.locator('[data-mbn=menu]').click()
        self.page.locator('#large-text-toggle').click()
        self.assertEqual(self.page.locator('#large-text-toggle').get_attribute('aria-pressed'), 'true')
        self.page.reload()
        self.page.locator('[data-mbn=bugun]').click()
        self.assertEqual(self.page.locator('#log-text').evaluate('e => getComputedStyle(e).fontSize'), '18px')
        self.assertEqual(self.page.locator('.log-card > div').first.evaluate('e => getComputedStyle(e).fontSize'), '18px')
        self.assertEqual(self.js('JSON.parse(localStorage.getItem(STORAGE_KEY)).logs[0].text'), 'İlk not')
        self.page.locator('#log-form summary').click()
        self.page.locator('[data-mood="Orta"]').click()
        self.assertEqual(self.page.locator('#log-form [aria-pressed=true]').get_attribute('data-mood'),'Orta')
        self.page.locator('[data-mbn=program]').click()
        day = self.page.get_by_role('button', name='Pazartesi', exact=True)
        day.press('Enter')
        self.assertEqual(day.get_attribute('aria-pressed'),'true')
        self.assertTrue(day.evaluate('e=>e===document.activeElement'))
        self.assertEqual(day.evaluate('e=>getComputedStyle(e).color'), 'rgb(15, 23, 42)')
        self.page.locator('[data-mbn=menu]').click()
        self.page.locator('#large-text-toggle').click()
        self.assertEqual(self.js('localStorage.getItem("gunluk_large_text")'),'0')


class DailyFlow(BrowserTest):
    def test_general_mode_program_and_switch_preserve_records(self):
        self.start()
        self.page.locator('[data-start-mode=genel]').click()
        self.page.wait_for_selector('#onboarding-card', state='hidden')
        self.assertNotIn('YKS', self.page.locator('#today-plain-summary').inner_text())
        self.page.locator('[data-mbn=program]').click()
        self.assertEqual(self.page.locator('#focus-subject-select').input_value(), 'Genel')
        self.page.locator('#toggle-yks-form').click()
        self.assertEqual(self.page.locator('#yks-subject').input_value(),'Genel Çalışma')
        self.page.get_by_role('button',name='Perşembe',exact=True).click()
        self.assertEqual(self.page.locator('#yks-day-select').input_value(),'3')
        self.page.locator('#yks-day-select').select_option('2')
        self.page.locator('#yks-topic').fill('20 dakika yürüyüş')
        self.page.locator('#yks-add-form button[type=submit]').click()
        self.page.wait_for_selector('#yks-program-list [data-yks-toggle]')
        self.assertIn('20 dakika yürüyüş', self.page.locator('#yks-program-list').inner_text())
        self.page.locator('[data-mbn=menu]').click()
        self.page.locator('#app-mode-toggle-btn').click()
        self.page.reload()
        self.assertEqual(self.js('[state.appMode,state.yksProgram[0].day,state.yksProgram[0].topic]'),
                         ['yks',2,'20 dakika yürüyüş'])
        self.page.locator('[data-mbn=bugun]').click()
        self.assertIn('YKS',self.page.locator('#today-plain-summary').inner_text())

    def test_compact_summary_preserves_features_and_typed_text(self):
        self.page.set_viewport_size({'width':900,'height':1820})
        self.start({MAIN:json.dumps(dict(LEGACY, theme='dark'))})
        self.assertEqual(self.js('state.appMode'),'yks')
        self.assertFalse(self.page.locator('#onboarding-card').is_visible())
        self.assertTrue(self.js("""document.querySelector('#log-text').getBoundingClientRect().bottom <
            document.querySelector('#mobile-bottom-nav').getBoundingClientRect().top"""))
        self.page.locator('#log-text').fill('Taslak')
        self.page.locator('#progress-toggle').click()
        self.assertTrue(self.page.locator('.quote-strip').is_visible())
        self.assertTrue(self.page.locator('#gamify-quest-desc').is_visible())
        self.page.locator('#toggle-add-habit').click()
        self.assertTrue(self.js("document.activeElement.id === 'habit-title'"))
        self.page.locator('#cancel-habit-btn').click()
        self.assertEqual(self.page.locator('#toggle-add-habit').get_attribute('aria-expanded'), 'false')
        self.assertEqual(self.page.locator('#log-text').input_value(), 'Taslak')
        self.page.reload()
        self.assertEqual(self.page.locator('#progress-toggle').get_attribute('aria-expanded'), 'true')
        self.page.locator('#progress-toggle').click()
        self.assertFalse(self.page.locator('#gamify-quest-desc').is_visible())
        self.assertEqual(self.js("state.logs[0].text"),'İlk not')
