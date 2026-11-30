"""Wall-clock acceptance: controlled PCM, actual ASR/privacy, OBS, HWNDs, budget.

--backend fake is explicitly a local plumbing check, never model acceptance.
--backend real uses only the assistant's official ChatGPT login.
"""
import argparse
import ctypes
from dataclasses import asdict
import json
from pathlib import Path
import queue
import statistics
import sys
import threading
import time
import tkinter as tk
import wave


class ExplicitSyntheticBackend:
    """Tool-only simulator. No such backend is selectable in the installed app."""
    last_usage={}
    def connect(self,cancel):
        from coach_types import BackendCapabilities
        return BackendCapabilities('fake','fake',False,True)
    def complete(self,request,cancel):
        return dict(current_problem_id='p1',problem_title='Локальная проверка · модель имитируется',
                    facts=[],checklist_changes=[],hint=None,summary='Это проверка локального потока, не анализ моделью.')
    def interrupt(self):pass
    def close(self):pass


def percentile(values,percent):
    if not values:return None
    return sorted(values)[max(0,min(len(values)-1,int((len(values)-1)*percent+.5)))]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--temp',type=Path,required=True);parser.add_argument('--minutes',type=float,default=20)
    parser.add_argument('--app-dir',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--backend',choices=['fake','real'],required=True)
    parser.add_argument('--audio',type=Path,required=True);parser.add_argument('--obs',action='store_true')
    parser.add_argument('--silence-seconds',type=float,default=300)
    parser.add_argument('--model',default='gpt-5.6-luna');args=parser.parse_args()
    sys.path.insert(0,str(args.app_dir))
    from pipeline import Settings,HOME
    from coach_backend import CoachBackend
    from coach_overlay import CoachOverlay
    from coach_types import CoachConfig
    from live_audio import LiveChunker,AudioFrame
    from live_coach import LiveCoach
    if args.temp.drive.upper()!='D:':raise ValueError('Acceptance artifacts must be on D:')
    args.temp.mkdir(parents=True,exist_ok=True)
    backend=CoachBackend(args.model) if args.backend=='real' else ExplicitSyntheticBackend()
    # Fail immediately on required login, before starting recording or warming models.
    backend.connect(threading.Event())
    import audioop
    with wave.open(str(args.audio)) as source:
        data=source.readframes(source.getnframes());rate=source.getframerate();channels=source.getnchannels()
    if channels==2:data=audioop.tomono(data,2,.5,.5)
    if rate!=16000:data,_=audioop.ratecv(data,2,1,rate,16000,None)
    source_pcm=data+b'\x00\x00'*16000
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    root=tk.Tk();root.withdraw()
    events=queue.Queue();health=[];visible=[];samples=[];safe=[];recording=None;recorded=None
    settings=Settings(home=args.temp/'acceptance-data')
    coach=LiveCoach(settings,backend,events.put,budget_path=HOME/'coaching/usage.json' if args.backend=='real' else None)
    overlay=CoachOverlay(root,lambda action:None,args.temp/'overlay.json')
    report=dict(backend=args.backend,simulated_model=args.backend=='fake',audio_source='controlled PCM at wall-clock speed',app_dir=str(args.app_dir),
        minutes=args.minutes,budget_enabled=True,obs=args.obs,health=health,visible=visible)
    stop=threading.Event();started=time.monotonic();producer=None
    try:
        if args.obs:
            from recorder import Recorder
            recording=Recorder(media_source=args.audio)
            recording.directory=args.temp/'recordings';recording.state_path=args.temp/'recorder-session.json'
            recorded=recording.start()
        sid=coach.start(CoachConfig(enabled=True,model_id=args.model),capture=False)
        started=time.monotonic();silence_calls=None
        def produce():
            chunker=LiveChunker(sid)
            next_at=started+args.silence_seconds
            while not stop.wait(max(0,next_at-time.monotonic())):
                if time.monotonic()-started>args.minutes*60-len(source_pcm)/32000-45:break
                origin=time.monotonic();offset=round((origin-coach.started)*16000)
                for index in range(0,len(source_pcm),1024):
                    due=origin+index/32000
                    if stop.wait(max(0,due-time.monotonic())):return
                    frame=AudioFrame(sid,'unknown',offset+index//2,source_pcm[index:index+1024])
                    for chunk in chunker.push(frame):coach.workers.submit_audio(chunk)
                next_at=max(next_at+40,time.monotonic()+1)
            for chunk in chunker.flush():coach.workers.submit_audio(chunk)
        producer=threading.Thread(target=produce,daemon=True);producer.start()
        import psutil
        process=psutil.Process();last_sample=0;last_print=0
        while time.monotonic()-started<args.minutes*60:
            now=time.monotonic();root.update()
            if silence_calls is None and now-started>=args.silence_seconds:
                silence_calls=coach.budget.usage()['session_calls']
            while not events.empty():
                event=events.get_nowait();stage=event['stage']
                if stage=='coach_text':safe.append(dict(end_ms=event['end_ms'],safe_ready=now-coach.started))
                elif stage in ('coach_reset','coach_snapshot'):
                    overlay.render(event['snapshot'],hint=event.get('hint'))
                    if stage=='coach_snapshot':visible.append(dict(seconds=now-coach.started,latency_s=event['latency_s'],hint=bool(event.get('hint'))))
                elif stage=='coach_health':
                    health.append(dict(seconds=now-coach.started,health=event.get('health'),kind=event.get('kind'),
                        failure_stage=event.get('failure_stage'),error_type=event.get('error_type')))
            if now-last_sample>=1:
                owned=[process]+process.children(recursive=True)
                samples.append(dict(seconds=now-started,rss_mib=sum(p.memory_info().rss for p in owned if p.is_running())/1048576,
                    cpu_percent=psutil.cpu_percent(),available_mib=psutil.virtual_memory().available/1048576))
                last_sample=now
            if now-last_print>=60:
                print(json.dumps(dict(elapsed_s=round(now-started),safe=len(safe),updates=len(visible),usage=coach.budget.usage(),paused=coach.paused)),flush=True);last_print=now
                progress=dict(elapsed_s=now-started,safe_segments=len(safe),visible=visible,health=health,
                    metrics=coach.metrics,usage=coach.budget.usage(),paused=coach.paused,pending_segments=len(coach.pending))
                (args.temp/'progress.json').write_text(json.dumps(progress,ensure_ascii=False,indent=2),encoding='utf-8')
            time.sleep(.04)
        stop.set()
        if producer:producer.join(timeout=5)
        if recording:recording.stop();recording.close();recording=None
        result=coach.stop(drain=True)
        latencies=[latency for metric in coach.metrics for latency in metric.get('segment_latencies_s',[metric['latency_s']])]
        report.update(silence_calls=silence_calls or 0,safe_segments=len(safe),safe_ready=safe,metrics=coach.metrics,
            usage=coach.budget.usage(),latency_p50_s=percentile(latencies,.5),latency_p95_s=percentile(latencies,.95),
            latency_max_s=max(latencies) if latencies else None,
            peak_rss_mib=max(s['rss_mib'] for s in samples),cpu_mean_percent=statistics.mean(s['cpu_percent'] for s in samples),
            min_available_mib=min(s['available_mib'] for s in samples),
            recording_bytes=recorded.stat().st_size if recorded else 0,result_exists=bool(result and result.exists()),
            elapsed_s=time.monotonic()-started)
        report['pending_segments']=len(coach.pending)
        report['passed']=bool(visible and not coach.partial and (silence_calls or 0)==0
            and not coach.pending and report['latency_p95_s']<=60 and all(m['request_chars']<=8000 for m in coach.metrics))
    except Exception as error:
        report.update(passed=False,error_type=type(error).__name__)
        raise
    finally:
        stop.set()
        if recording:recording.close()
        if coach.active:coach.stop(drain=False)
        overlay.close();root.destroy()
        (args.temp/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in report.items() if k not in ('health','visible','safe_ready','metrics')},ensure_ascii=True),flush=True)
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
