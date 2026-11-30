"""Real main-button -> OBS + WASAPI -> GigaAM/Metrika -> account model -> native stop.

Only controlled loopback phrases enter the test's privacy/model pipeline. The
existing full-file conversion is outside this UI acceptance and is not started.
"""
import argparse
import ctypes
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import tkinter as tk
import winsound
import wave


def main():
    p=argparse.ArgumentParser();p.add_argument('--temp',type=Path,required=True)
    p.add_argument('--audio',type=Path,required=True);p.add_argument('--app-dir',type=Path,required=True);args=p.parse_args()
    assert args.temp.drive.upper()=='D:';args.temp.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(args.app_dir))
    import app,recorder,live_coach
    from pipeline import HOME
    base_recorder=recorder.Recorder;raw_event=live_coach.LiveCoach._worker_event
    dropped=[0];health=[];failures=[];filtered_count=[0]
    raw_coach_event=live_coach.LiveCoach._event
    raw_complete=live_coach.CoachBackend.complete
    raw_sanitize=live_coach.LiveCoach._sanitize_reply
    def observe_sanitize(self,reply):
        try:safe=raw_sanitize(self,reply)
        except Exception as error:
            failures.append(dict(type=type(error).__name__,message=str(error),phase='local_reply_filter'));raise
        (args.temp/('filtered-reply-'+str(filtered_count[0])+'.json')).write_text(json.dumps(safe,ensure_ascii=False,indent=2),encoding='utf-8')
        filtered_count[0]+=1
        return safe
    raw_apply=live_coach.CoachState.apply
    def observe_apply(self,key,reply):
        registered=self.requests.get(key.request_id)
        accepted=raw_apply(self,key,reply)
        if not accepted:
            failures.append(dict(type='StateRejected',phase='evidence',generation=self.generation,revision=self.revision,
                request_generation=key.generation,request_revision=key.base_revision,
                allowed_rules=sorted(registered[2]) if registered else [],reply_index=filtered_count[0]-1))
        return accepted
    def observe_health(self,event_kind,**data):
        if event_kind=='health':
            health.append({k:v for k,v in data.items() if k in ('health','failure_stage','error_type','kind','message')})
        raw_coach_event(self,event_kind,**data)
    def observe_complete(self,request,cancel):
        try:return raw_complete(self,request,cancel)
        except Exception as error:
            failures.append(dict(type=type(error).__name__,message=str(error),model=self.model_id,phase=self.phase,context_chars=request.context_chars))
            raise
    def controlled(home):
        value=base_recorder(home=HOME,media_source=args.audio)
        value.directory=args.temp/'recordings';value.state_path=args.temp/'recorder.json'
        return value
    def control_audio(self,event):
        if event.get('stage')=='raw_segment':
            segment=event['segment'];text=segment['text'].casefold()
            if segment['source']!='loopback' or not any(t in text for t in ('теги','три часа','передел')):
                dropped[0]+=1;return
        raw_event(self,event)
    recorder.Recorder=controlled;live_coach.LiveCoach._worker_event=control_audio
    live_coach.LiveCoach._event=observe_health;live_coach.CoachBackend.complete=observe_complete
    live_coach.LiveCoach._sanitize_reply=observe_sanitize
    live_coach.CoachState.apply=observe_apply
    app.HOME=args.temp/'app-data'
    ctypes.windll.shcore.SetProcessDpiAwareness(1);app.load_private_fonts()
    root=tk.Tk();root.attributes('-alpha',0)
    ui=app.App(root,SimpleNamespace(file=None,preview=False,start='00:05:00',autorun=False,exit_after_run=False,status_file=None,no_open=True))
    conversion=[];ui.start_conversion=lambda:conversion.append(bool(not ui.coach.active and not ui.coach.workers.children))
    report=dict(passed=False,real_model=True,real_wasapi=True,input='controlled loopback phrases',full_file_conversion_tested=False)
    started=time.monotonic();played=False;stopping=False;recording_at=None;capture_at=None
    initial_at=None;answered=False;play_at=None;initial_points=[]
    with wave.open(str(args.audio)) as audio:audio_duration=audio.getnframes()/audio.getframerate()
    try:
        ui.record_button.invoke()
        before=time.monotonic();ui.coach_button.invoke()
        report['overlay_after_click_s']=time.monotonic()-before
        assert ui.coach_overlay.visible and ui.coach_window.window.winfo_exists()
        assert not ui.coach_overlay.health.get('recording')
        ui.coach_window.window.attributes('-alpha',0)
        ui.coach_window.prep.insert('1.0','Участник — Иван Петров. Разговор про SCADA. Цель ещё не сформулирована.')
        ui.coach_window.apply_context()
        deadline=started+300;last_print=0
        while time.monotonic()<deadline:
            root.update();now=time.monotonic()
            if ui.state=='recording' and recording_at is None:
                recording_at=now-started;assert ui.coach_overlay.health.get('recording')
            coach=ui.coach
            if coach and coach.paused:raise AssertionError('Analysis paused; see health/failure report')
            if coach and coach.workers and len(coach.workers.ready)==2 and capture_at is None:capture_at=now-started
            if (coach and coach.metrics and not played and ui.coach_window.snapshot
                    and ui.coach_window.snapshot['revision']==coach.state.revision):
                current=coach.state.snapshot();initial_points=[v['title'] for v in current['problems'][current['current_problem_id']]['checkpoints'].values()]
                assert initial_points
                initial_at=now-started
                ui.coach_window.refresh_context()
                assert ui.coach_window.visible_questions,'Expected clarification for unspecified meeting goal'
                ident,question=ui.coach_window.visible_questions[0]
                ui.coach_window.answer_values[ident][1].set('Выяснить последний ручной перенос тегов, затраты и причины ошибок.')
                ui.coach_window.apply_context();answered=True
                winsound.PlaySound(str(args.audio),winsound.SND_FILENAME|winsound.SND_ASYNC);played=True;play_at=now
            audio_analyzed=bool(coach and any('loopback' in m.get('sources',[]) for m in coach.metrics))
            if audio_analyzed and played and now-play_at>audio_duration+8 and not coach.pending and not stopping:
                evidence=[e for p in coach.state.data['problems'].values() for point in p['checkpoints'].values()
                    if point['status']=='evidence' for e in point['evidence'] if e.get('source')=='loopback']
                assert evidence,'No confirmed checkpoint from real recognized speech'
                assert coach.state.data['answered_question_ids'],'Quick answer was not applied'
                report['confirmed_speech_evidence']=evidence
                assert 'Иван' not in coach.config.safe_preparation and 'Петров' not in coach.config.safe_preparation
                assert coach.config.safe_preparation
                area=ui.coach_overlay.areas[1]
                box=next(box for box,action in area.buttons if action=='stop')
                x=(box[0]+box[2])//2;y=(box[1]+box[3])//2
                user=area.user;user.SendMessageW.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_size_t,ctypes.c_ssize_t]
                user.SendMessageW(area.hwnd,0x202,0,(y<<16)|x);stopping=True
            if conversion:break
            if now-last_print>=30:
                print(json.dumps(dict(elapsed_s=round(now-started),state=ui.state,played=played,updates=len(coach.metrics) if coach else 0,
                    health=health[-1:] if health else [],failures=failures)),flush=True);last_print=now
            time.sleep(.05)
        assert conversion==[True] and played and ui.state=='idle'
        coach=ui.coach;assert coach.metrics and not coach.active and not ui.coach_overlay
        report.update(passed=True,recording_confirmed_s=recording_at,models_ready_s=capture_at,
            context_anonymized=True,native_stop=True,released_before_conversion=True,
            initial_checkpoints_before_audio=initial_points,initial_checkpoints_s=initial_at,quick_answer_submitted=answered,
            answered_ids=coach.state.snapshot()['answered_question_ids'],
            updates=len(coach.metrics),latencies_s=[m['latency_s'] for m in coach.metrics],usage=coach.budget.usage(),
            ignored_other_audio_segments=dropped[0],elapsed_s=time.monotonic()-started)
    finally:
        winsound.PlaySound(None,0)
        if ui.coach and ui.coach.active:ui.coach.stop(drain=False)
        if ui.recorder:ui.recorder.close()
        if ui.coach_overlay:ui.coach_overlay.close();ui.coach_overlay=None
        if ui.coach_window:ui.coach_window.close()
        report.update(health=health,failures=failures)
        if ui.coach:report.update(metrics=ui.coach.metrics,usage=ui.coach.budget.usage())
        root.destroy();recorder.Recorder=base_recorder;live_coach.LiveCoach._worker_event=raw_event
        live_coach.LiveCoach._event=raw_coach_event;live_coach.CoachBackend.complete=raw_complete
        live_coach.LiveCoach._sanitize_reply=raw_sanitize
        live_coach.CoachState.apply=raw_apply
        (args.temp/'one-click.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True),flush=True)


if __name__=='__main__':main()
