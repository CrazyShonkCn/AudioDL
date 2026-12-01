import importlib.util, pathlib, tempfile, unittest, sys, threading, json, urllib.request
from unittest.mock import patch
from http.server import ThreadingHTTPServer
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('app',ROOT/'audio_dl.py')
app=importlib.util.module_from_spec(spec);spec.loader.exec_module(app)

class Reliability(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=pathlib.Path(self.tmp.name)
        app.DATA_DIR=str(self.base);app.APP_DIR=str(self.base);app.BIN_DIR=str(self.base/'bin')
        app.SETTINGS_PATH=str(self.base/'settings.json');app.SETTINGS=dict(app.DEFAULT_SETTINGS,outdir=str(self.base))
        app.JOB=app.Job();app._CANCEL.clear();app._BIN_CACHE.clear()
        app._TASK.options=app.SETTINGS;app._TASK.url='https://example.com/a'
    def tearDown(self):self.tmp.cleanup()
    def test_silent_process_deadline(self):
        self.assertEqual(app.run_live([sys.executable,'-c','import time;time.sleep(10)'],timeout=.2),124)
    def test_cancel_child(self):
        timer=threading.Timer(.2,app.cancel_job);timer.start()
        try:self.assertNotEqual(app.run_live([sys.executable,'-c','import time;time.sleep(10)']),0)
        finally:timer.join()
    def test_bad_binary_rejected(self):
        pathlib.Path(app.BIN_DIR).mkdir();(pathlib.Path(app.BIN_DIR)/'yt-dlp.exe').write_bytes(b'')
        with patch.object(app,'_system_binary',return_value=(None,'')),patch.object(app,'LEGACY_BIN',str(self.base)):
            self.assertIsNone(app.find_binary('yt-dlp'))
    def test_cache_survives_retry(self):
        folder=pathlib.Path(app.fresh_dir('audio'));f=folder/'partial.part';f.write_bytes(b'abc')
        self.assertEqual(folder,pathlib.Path(app.fresh_dir('audio')));self.assertEqual(f.read_bytes(),b'abc')
        self.assertTrue(folder.is_relative_to(self.base))
    def test_settings_wrong_types(self):
        pathlib.Path(app.SETTINGS_PATH).write_text('{"outdir":[],"fmt":12}')
        self.assertEqual(app.load_settings()['fmt'],'wav')
    def test_recovery(self):
        app.persist_job(['https://example.com/a'],'video',app.SETTINGS);app.restore_job()
        self.assertEqual(app.JOB.failed_urls,['https://example.com/a']);self.assertEqual(app.JOB.mode,'video')
    def test_watchdog_busy_no_exit(self):
        app.JOB.status='running';app._EVER_SEEN=True;app._LAST_SEEN=1;app.IDLE_SECONDS=1
        with patch.object(app.time,'sleep',side_effect=[None,SystemExit]),patch.object(app.time,'monotonic',return_value=1000),patch.object(app.os,'_exit') as ex:
            with self.assertRaises(SystemExit):app._watchdog()
            ex.assert_not_called()
    def test_checksum_mismatch(self):
        f=self.base/'engine.exe';f.write_bytes(b'abc')
        def mock(url,dest,label):pathlib.Path(dest).write_text('0'*64)
        with patch.object(app,'_download',side_effect=mock):
            with self.assertRaises(OSError):app.verify_download(str(f),'https://example.com/sum','engine.exe')
    def test_api_admission_and_origin(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),app.Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
        def send(origin=None):
            headers={'Content-Type':'application/json'}
            if origin:headers['Origin']=origin
            req=urllib.request.Request(f'http://127.0.0.1:{server.server_port}/api/start',data=json.dumps({'urls':['https://example.com/a']}).encode(),headers=headers)
            try:
                with urllib.request.urlopen(req) as r:return r.status
            except urllib.error.HTTPError as e:return e.code
        try:
            with patch.object(app,'find_binary',return_value='fixture.exe'),patch.object(app,'worker'):
                self.assertEqual(send('https://other.example'),403)
                self.assertEqual(send(),200);self.assertEqual(send(),409)
        finally:server.shutdown();server.server_close()

if __name__=='__main__':unittest.main()
