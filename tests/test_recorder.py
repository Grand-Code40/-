"""Recorder contract tests; temporary files are confined to the designated D: task folder."""
import configparser
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

import recorder

TEST_ROOT = Path(r'D:\DrawingAI_runs\meeting-recorder-2026-11-02\tests')


def setUpModule():
    TEST_ROOT.mkdir(parents=True,exist_ok=True)


class ConfigurationTests(unittest.TestCase):
    def test_geometry_fits_720p_preserves_shape_and_does_not_upscale(self):
        self.assertTrue(hasattr(recorder, 'fit_video'), 'compact recording geometry is missing')
        for width, height, expected in [(1920,1080,(1280,720)), (3440,1440,(1280,534)),
                                         (1080,1920,(404,720)), (800,600,(800,600))]:
            with self.subTest(size=(width,height)):
                self.assertEqual(recorder.fit_video(width,height), expected)

    def test_isolated_configuration_has_one_compact_mkv_audio_track_and_no_live_sources(self):
        self.assertTrue(hasattr(recorder, 'write_configuration'), 'portable configuration is missing')
        with tempfile.TemporaryDirectory(dir=TEST_ROOT) as scratch:
            root=Path(scratch)
            output=root/'recordings'/'meeting.mkv'
            recorder.write_configuration(root/'runtime',output,(1920,1080),
                                         'obs_qsv11_v2',50123,'a'*48)
            config=root/'runtime/config/obs-studio'
            ini=configparser.ConfigParser(interpolation=None)
            ini.read(config/'basic/profiles/Meeting/basic.ini',encoding='utf-8')
            self.assertEqual(ini['Output']['Mode'],'Advanced')
            self.assertEqual(ini['Output']['FilenameFormatting'],'meeting')
            self.assertEqual(ini['AdvOut']['RecFilePath'],output.parent.as_posix())
            self.assertEqual(ini['AdvOut']['RecFormat2'],'mkv')
            self.assertEqual(ini['AdvOut']['RecTracks'],'1')
            self.assertEqual(ini['AdvOut']['Track1Bitrate'],'96')
            self.assertEqual((ini['Video']['OutputCX'],ini['Video']['OutputCY']),('1280','720'))
            self.assertEqual((ini['Video']['FPSNum'],ini['Video']['FPSDen']),('20','1'))
            enc=json.loads((config/'basic/profiles/Meeting/recordEncoder.json').read_text())
            self.assertEqual((enc['rate_control'],enc['bitrate']),('CBR',1200))
            scene=json.loads((config/'basic/scenes/Meeting.json').read_text())
            self.assertEqual([s['id'] for s in scene['sources']],['scene'])
            self.assertFalse(any(k.startswith(('DesktopAudioDevice','AuxAudioDevice')) for k in scene))
            ws=json.loads((config/'plugin_config/obs-websocket/config.json').read_text())
            self.assertTrue(ws['auth_required'])
            self.assertEqual(ws['server_password'],'a'*48)
            self.assertEqual(ws['server_port'],50123)

    def test_missing_installation_explains_how_to_restore_it(self):
        self.assertTrue(hasattr(recorder, 'check_installation'), 'installation check is missing')
        with tempfile.TemporaryDirectory(dir=TEST_ROOT) as scratch:
            with self.assertRaisesRegex(RuntimeError,'setup_recorder'):
                recorder.check_installation(Path(scratch))


class BackendFixture:
    """External OBS boundary, with real temporary media and durable recorder state."""
    instances=[]
    fail_qsv=False

    def __init__(self, runtime, output, size, monitor, media_source, encoder):
        self.output=output
        self.encoder=encoder
        self.closed=False
        self.active=False
        self.instances.append(self)

    def start(self):
        if self.fail_qsv and self.encoder=='obs_qsv11_v2':
            raise recorder.RecorderError('QSV unavailable')
        self.output.write_bytes(b'matroska fixture')
        self.active=True

    def status(self):
        return {'outputActive':self.active,'outputDuration':2200,'outputBytes':15}

    def stop(self):
        self.active=False
        self.output.write_bytes(b'finalized matroska fixture')
        return self.output

    def close(self):
        self.closed=True
        self.active=False


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(recorder,'Recorder'),'recording lifecycle is missing')
        self.scratch=tempfile.TemporaryDirectory(dir=TEST_ROOT)
        self.addCleanup(self.scratch.cleanup)
        self.home=Path(self.scratch.name)
        BackendFixture.instances=[]
        BackendFixture.fail_qsv=False
        self.patches=[patch.object(recorder,'check_installation',return_value=self.home/'runtime'),
                      patch.object(recorder,'_primary_monitor',return_value=(1920,1080,r'\\.\DISPLAY1')),
                      patch.object(recorder,'_OBSBackend',BackendFixture)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def make(self):
        engine=recorder.Recorder(self.home)
        self.addCleanup(engine.close)
        return engine

    def test_duplicate_start_and_stop_preserve_one_finalized_file(self):
        engine=self.make()
        path=engine.start()
        self.assertEqual(engine.start(),path)
        self.assertEqual(engine.status()['active'],True)
        self.assertEqual(engine.stop(),path)
        self.assertEqual(engine.stop(),path)
        self.assertEqual(path.read_bytes(),b'finalized matroska fixture')
        self.assertFalse(engine.status()['active'])
        self.assertEqual(len(list((self.home/'recordings').glob('*.mkv'))),1)
        self.assertTrue(BackendFixture.instances[0].closed)

    def test_second_owner_cannot_start_or_stop_first_owners_recording(self):
        first=self.make(); second=self.make()
        path=first.start()
        with self.assertRaisesRegex(recorder.RecorderError,'друг'):
            second.start()
        second.close()
        self.assertTrue(first.status()['active'])
        self.assertEqual(first.stop(),path)

    def test_low_space_rejects_start_before_any_process_launch(self):
        engine=self.make()
        with patch.object(recorder,'_free_bytes',return_value=100):
            with self.assertRaisesRegex(recorder.RecorderError,'мест'):
                engine.start()
        self.assertEqual(BackendFixture.instances,[])

    def test_fallback_finalizes_with_cpu_when_hardware_start_fails(self):
        BackendFixture.fail_qsv=True
        engine=self.make()
        path=engine.start()
        self.assertEqual(engine.status()['encoder'],'obs_x264')
        engine.close()
        self.assertEqual(path.read_bytes(),b'finalized matroska fixture')
        self.assertTrue(all(item.closed for item in BackendFixture.instances))

    def test_disk_guard_stops_and_preserves_media_without_ui_polling(self):
        engine=self.make(); path=engine.start()
        with patch.object(recorder,'_free_bytes',return_value=100):
            deadline=time.monotonic()+4
            while engine.status()['active'] and time.monotonic()<deadline:
                time.sleep(.03)
        self.assertFalse(engine.status()['active'])
        self.assertIn('мест',engine.status()['error'])
        self.assertEqual(path.read_bytes(),b'finalized matroska fixture')

    def test_close_during_recording_finalizes_before_releasing_lock(self):
        engine=self.make(); path=engine.start()
        self.assertEqual(engine.close(),path)
        self.assertEqual(path.read_bytes(),b'finalized matroska fixture')
        another=self.make()
        self.assertNotEqual(another.start(),path)

    def test_crash_recovery_lists_saved_media_without_resuming_capture(self):
        folder=self.home/'recordings'; folder.mkdir()
        media=folder/'interrupted.mkv'; media.write_bytes(b'recoverable media')
        state=self.home/'recorder/session.json'; state.parent.mkdir()
        state.write_text(json.dumps({'state':'recording','path':str(media),'seconds':8.2}),encoding='utf-8')
        engine=self.make()
        recovered=engine.recover()
        self.assertEqual(recovered,media)
        self.assertEqual(media.read_bytes(),b'recoverable media')
        self.assertFalse(engine.status()['active'])
        self.assertEqual(BackendFixture.instances,[])
        self.assertEqual(json.loads(state.read_text())['state'],'interrupted')

    def test_recovery_never_claims_an_arbitrary_file_from_corrupt_state(self):
        other=self.home/'unrelated.mkv'; other.write_bytes(b'not ours')
        state=self.home/'recorder/session.json'; state.parent.mkdir()
        state.write_text(json.dumps({'state':'recording','path':str(other)}),encoding='utf-8')
        engine=self.make()
        self.assertIsNone(engine.recover())
        self.assertEqual(other.read_bytes(),b'not ours')

    def test_failed_start_cannot_return_a_nonexistent_recording_on_stop(self):
        engine=self.make()
        with patch.object(BackendFixture,'start',side_effect=recorder.RecorderError('encoder failed')):
            with self.assertRaises(recorder.RecorderError):
                engine.start()
        with self.assertRaises(recorder.RecorderError):
            engine.stop()
        self.assertIsNone(engine.close())

    def test_stop_error_preserves_partial_media_and_releases_only_its_owner(self):
        engine=self.make(); path=engine.start()
        with patch.object(BackendFixture,'stop',side_effect=OSError('disconnected')):
            with self.assertRaises(recorder.RecorderError):
                engine.stop()
        self.assertTrue(path.exists())
        self.assertTrue(BackendFixture.instances[0].closed)
        another=self.make()
        self.assertNotEqual(another.start(),path)

    def test_recovery_ignores_malformed_metadata_without_losing_media(self):
        folder=self.home/'recordings'; folder.mkdir()
        media=folder/'interrupted.mkv'; media.write_bytes(b'recoverable media')
        state=self.home/'recorder/session.json'; state.parent.mkdir()
        engine=self.make()
        for document in [[], {'path':str(media),'state':'recording','seconds':'invalid'}]:
            state.write_text(json.dumps(document),encoding='utf-8')
            self.assertIsNone(engine.recover())
        self.assertEqual(media.read_bytes(),b'recoverable media')

    def test_metadata_failure_after_encoder_start_finalizes_media_and_clears_active_state(self):
        engine=self.make()
        write=recorder._json_write
        def fail_recording_state(path,value):
            if value.get('state')=='recording':
                raise OSError('cannot publish recording state')
            write(path,value)
        with patch.object(recorder,'_json_write',side_effect=fail_recording_state):
            with self.assertRaises(recorder.RecorderError):
                engine.start()
        self.assertFalse(engine.status()['active'])
        path=Path(engine.status()['path'])
        self.assertEqual(path.read_bytes(),b'finalized matroska fixture')


class InputProtocolFixture:
    def __init__(self):
        self.inputs={}
        self.audio={}

    def call(self, request, **data):
        if request=='CreateInput':
            name=data['inputName']
            if name in self.inputs:
                raise AssertionError('duplicate input')
            self.inputs[name]=data
            return {'sceneItemId':len(self.inputs)}
        if request=='SetInputAudioTracks':
            self.audio[data['inputName']]=data['inputAudioTracks']
        if request=='GetInputPropertiesListPropertyItems':
            return {'propertyItems':[{'itemName':'Default','itemValue':'default','itemEnabled':True},
                                     {'itemName':'Fixture audio device','itemValue':'device-id','itemEnabled':True}]}
        return {}


class SourceIsolationTests(unittest.TestCase):
    def test_screen_source_uses_primary_display_and_each_default_audio_once(self):
        self.assertTrue(hasattr(recorder._OBSBackend,'_configure_inputs'),'OBS source configuration is missing')
        backend=recorder._OBSBackend(Path('runtime'),Path('meeting.mkv'),(1920,1080),r'\\.\DISPLAY2',None,'obs_x264')
        protocol=InputProtocolFixture(); backend.client=protocol
        backend._configure_inputs()
        inputs=list(protocol.inputs.values())
        self.assertEqual([x['inputKind'] for x in inputs],['monitor_capture','wasapi_output_capture','wasapi_input_capture'])
        self.assertEqual(inputs[0]['inputSettings']['monitor_id'],r'\\.\DISPLAY2')
        self.assertEqual([x['inputSettings']['device_id'] for x in inputs[1:]],['default','default'])
        for value in protocol.audio.values():
            self.assertEqual(value,{'1':True,'2':False,'3':False,'4':False,'5':False,'6':False})
        self.assertEqual(len(protocol.audio),2)

    def test_controlled_media_source_never_opens_screen_microphone_or_playback(self):
        self.assertTrue(hasattr(recorder._OBSBackend,'_configure_inputs'),'OBS source configuration is missing')
        source=Path(r'D:\DrawingAI_runs\meeting-recorder-2026-11-02\fixture.mkv')
        backend=recorder._OBSBackend(Path('runtime'),Path('meeting.mkv'),(1280,720),None,source,'obs_x264')
        protocol=InputProtocolFixture(); backend.client=protocol
        backend._configure_inputs()
        self.assertEqual([x['inputKind'] for x in protocol.inputs.values()],['ffmpeg_source'])
        settings=next(iter(protocol.inputs.values()))['inputSettings']
        self.assertEqual(settings['local_file'],str(source))
        self.assertTrue(settings['is_local_file'])


@unittest.skipUnless(os.environ.get('RECORDER_INTEGRATION_HOME'),'explicit synthetic OBS integration only')
class SyntheticIntegrationTests(unittest.TestCase):
    def fixture(self):
        home=Path(os.environ['RECORDER_INTEGRATION_HOME'])
        ffmpeg=Path(r'D:\DrawingAI_runs\transcription-2026-11-01\.venv\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v7.1.exe')
        source=home/'controlled-fixture.mkv'
        subprocess.run([str(ffmpeg),'-hide_banner','-loglevel','error','-y',
                        '-f','lavfi','-i','testsrc2=size=1280x720:rate=20',
                        '-f','lavfi','-i','sine=frequency=440:sample_rate=48000',
                        '-f','lavfi','-i','sine=frequency=880:sample_rate=48000',
                        '-filter_complex','[1:a][2:a]amix=inputs=2[a]',
                        '-map','0:v','-map','[a]','-t','5','-c:v','libx264','-preset','veryfast',
                        '-crf','24','-c:a','aac','-b:a','96k',str(source)],check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return home,ffmpeg,source

    def test_controlled_video_and_tones_produce_playable_compact_mkv(self):
        self.assertTrue(hasattr(recorder._OBSBackend,'start'),'real OBS backend is missing')
        home,ffmpeg,source=self.fixture()
        engine=recorder.Recorder(home,media_source=source)
        self.addCleanup(engine.close)
        started=time.monotonic()
        output=engine.start()
        startup=time.monotonic()-started
        duration=float(os.environ.get('RECORDER_INTEGRATION_SECONDS','8'))
        deadline=time.monotonic()+duration
        while time.monotonic()<deadline:
            self.assertTrue(engine.status()['active'],engine.status())
            time.sleep(.25)
        running=engine.status()
        stopped=time.monotonic()
        self.assertEqual(engine.stop(),output)
        stop_seconds=time.monotonic()-stopped
        info=subprocess.run([str(ffmpeg),'-hide_banner','-i',str(output),'-t','1','-f','null','NUL'],
                            capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
        detail=info.stderr.decode('utf-8','replace')
        self.assertEqual(info.returncode,0,detail)
        self.assertRegex(detail,r'Video: h264.*1280x720.*20 fps')
        self.assertRegex(detail,r'Audio: aac.*48000 Hz')
        self.assertLess(output.stat().st_size/duration,220000)
        audio=subprocess.run([str(ffmpeg),'-v','error','-i',str(output),'-map','0:a:0','-t','1',
                              '-f','s16le','pipe:1'],capture_output=True,check=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        import array
        samples=array.array('h',audio.stdout)
        rms=(sum(value*value for value in samples)/len(samples))**.5
        self.assertGreater(rms,100,'generated tones are missing from recorded audio')
        report={'output':str(output),'startup_seconds':startup,'stop_seconds':stop_seconds,
                'requested_seconds':duration,'status':running,'bytes':output.stat().st_size,
                'audio_rms':rms,'ffmpeg':detail}
        (home/'synthetic-verification.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in report.items() if k!='ffmpeg'}),flush=True)

    def test_cpu_encoder_records_a_playable_fallback(self):
        home,ffmpeg,source=self.fixture()
        output=home/'recordings'/('cpu_'+uuid.uuid4().hex[:8]+'.mkv')
        output.parent.mkdir(parents=True,exist_ok=True)
        backend=recorder._OBSBackend(recorder.check_installation(home),output,(1280,720),None,source,'obs_x264')
        self.addCleanup(backend.close)
        backend.start()
        time.sleep(3)
        self.assertTrue(backend.status()['outputActive'])
        self.assertEqual(backend.stop(),output)
        backend.close()
        result=subprocess.run([str(ffmpeg),'-v','error','-i',str(output),'-t','1','-f','null','NUL'],
                              capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertGreater(output.stat().st_size,1000)
        (home/'cpu-verification.json').write_text(json.dumps({'output':str(output),'bytes':output.stat().st_size}),encoding='utf-8')

    def test_parent_crash_kills_only_owned_obs_and_leaves_recoverable_mkv(self):
        home,ffmpeg,source=self.fixture()
        sentinel=subprocess.Popen([sys.executable,'-B','-c','import time; time.sleep(60)'],
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            program=('import json,os,sys,time; import recorder; '
                     'r=recorder.Recorder(sys.argv[1],media_source=sys.argv[2]); p=r.start(); '
                     'print(json.dumps({"path":str(p),"pid":r._backend.process.pid}),flush=True); '
                     'time.sleep(4); os._exit(99)')
            result=subprocess.run([sys.executable,'-B','-c',program,str(home),str(source)],
                                  capture_output=True,text=True,timeout=45,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode,99,result.stderr)
            owned=json.loads(result.stdout)
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_int,ctypes.c_ulong]
            kernel.OpenProcess.restype=ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
            kernel.CloseHandle.argtypes=[ctypes.c_void_p]
            handle=kernel.OpenProcess(0x100000,False,owned['pid'])
            if handle:
                try:
                    self.assertEqual(kernel.WaitForSingleObject(handle,5000),0,'owned OBS survived parent crash')
                finally:
                    kernel.CloseHandle(handle)
            self.assertIsNone(sentinel.poll(),'unrelated process was stopped')
            restored=recorder.Recorder(home)
            self.addCleanup(restored.close)
            path=restored.recover()
            self.assertEqual(path,Path(owned['path']))
            self.assertFalse(restored.status()['active'])
            decode=subprocess.run([str(ffmpeg),'-v','error','-i',str(path),'-t','1','-f','null','NUL'],
                                  capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(decode.returncode,0,decode.stderr)
            (home/'crash-verification.json').write_text(json.dumps({'output':str(path),'bytes':path.stat().st_size,
                                                                  'owned_pid':owned['pid'],'recovered':True}),encoding='utf-8')
        finally:
            sentinel.terminate(); sentinel.wait(timeout=5)


if __name__ == '__main__':
    TEST_ROOT.mkdir(parents=True,exist_ok=True)
    unittest.main()
