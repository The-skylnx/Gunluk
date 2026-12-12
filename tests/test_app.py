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

    def test_stale_tab_cannot_overwrite_newer_storage(self):
        self.start({MAIN: json.dumps(LEGACY)})
        self.js("localStorage.setItem(STORAGE_KEY, JSON.stringify({logs:[{text:'Yeni'}],habits:[]}))")
        self.assertFalse(self.js("saveState()"))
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
