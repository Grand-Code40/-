"""Shared-mode WASAPI mic/loopback and stateful mono PCM16 speech chunks."""
from dataclasses import dataclass
import audioop
import threading
import time

RATE=16000


@dataclass(frozen=True)
class AudioFrame:
    session_id:str
    source:str
    start_sample:int
    pcm16:bytes


@dataclass(frozen=True)
class SpeechChunk:
    session_id:str
    chunk_id:str
    source:str
    start_sample:int
    pcm16:bytes
    utterance_end:bool


class StreamResampler:
    def __init__(self,rate):self.rate=int(rate);self.state=None
    def push(self,data):
        output,self.state=audioop.ratecv(data,2,1,self.rate,RATE,self.state)
        return output


class SileroStream:
    def __init__(self):
        import numpy as np
        from speech_activity import _create_infer_request,DEFAULT_VAD_MODEL
        self.np=np;self.request=_create_infer_request(DEFAULT_VAD_MODEL)
        self.state=np.zeros((2,1,128),dtype=np.float32);self.context=np.zeros((1,64),dtype=np.float32)
    def __call__(self,pcm):
        np=self.np;frame=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
        inputs=np.concatenate((self.context,np.pad(frame,(0,512-len(frame)))[None,:]),axis=1)
        result=self.request.infer(dict(input=inputs,state=self.state))
        self.state=np.array(result['stateN'],copy=True);self.context=inputs[:,-64:].copy()
        return float(result['output'][0,0])


class LiveChunker:
    def __init__(self,session_id,probability=None,max_seconds=12):
        self.session_id=session_id;self.detector_factory=SileroStream
        self.probability=probability;self.channels={};self.counter=0;self.limit=int(max_seconds*RATE)

    def push(self,frame):
        channel=self.channels.setdefault(frame.source,dict(buffer=bytearray(),offset=frame.start_sample,
            active=False,silent=0,pre=bytearray(),speech=0,detector=self.probability))
        if channel['detector'] is None:channel['detector']=self.detector_factory()
        result=[]
        for offset in range(0,len(frame.pcm16),1024):
            pcm=frame.pcm16[offset:offset+1024]
            p=channel['detector'](pcm);n=len(pcm)//2
            if not channel['active']:
                if p<0.45:
                    channel['pre'].extend(pcm);channel['pre']=channel['pre'][-6400*2:];continue
                channel['active']=True
                channel['offset']=frame.start_sample+offset//2-len(channel['pre'])//2
                channel['buffer']=channel['pre'];channel['pre']=bytearray();channel['speech']=0
            channel['buffer'].extend(pcm)
            channel['silent']=channel['silent']+n if p<0.3 else 0
            if p>=0.3:channel['speech']+=n
            final=channel['silent']>=8000
            if len(channel['buffer'])//2>=self.limit or final:
                if channel['speech']>=1536 or not final:
                    self.counter+=1
                    result.append(SpeechChunk(self.session_id,str(self.counter),frame.source,
                        channel['offset'],bytes(channel['buffer']),final))
                channel['offset']+=len(channel['buffer'])//2
                channel['buffer']=bytearray();channel['silent']=channel['speech']=0
                if final:channel['active']=False
        return result

    def flush(self):
        chunks=[]
        for source,c in self.channels.items():
            if c['buffer'] and c['speech']>=1536:
                self.counter+=1
                chunks.append(SpeechChunk(self.session_id,str(self.counter),source,c['offset'],bytes(c['buffer']),True))
            c['buffer'].clear()
        return chunks


class AudioCapture:
    def __init__(self,session_id):
        self.session_id=session_id;self.stop_event=threading.Event();self.threads=[];self.streams=[]
        self.origin=time.monotonic();self.pa=None

    def start(self,emit_frame,emit_health):
        import pyaudiowpatch as pa
        self.pa=pa.PyAudio();host=self.pa.get_host_api_info_by_type(pa.paWASAPI)
        devices=[]
        try:devices.append(('mic',self.pa.get_device_info_by_index(host['defaultInputDevice'])))
        except (OSError,ValueError):emit_health(dict(stage='gap',source='mic'))
        try:devices.append(('loopback',self.pa.get_default_wasapi_loopback()))
        except (OSError,ValueError):emit_health(dict(stage='gap',source='loopback'))
        for source,device in devices:
            def capture(source=source,device=device):
                rate=int(device['defaultSampleRate']);channels=min(2,int(device['maxInputChannels']))
                converter=StreamResampler(rate);pending=b''
                offset=round((time.monotonic()-self.origin)*RATE)
                stream=None
                try:
                    stream=self.pa.open(format=pa.paInt16,channels=channels,rate=rate,input=True,
                        input_device_index=device['index'],frames_per_buffer=max(512,rate//20))
                    self.streams.append(stream)
                    emit_health(dict(stage='capture_ready',source=source))
                    while not self.stop_event.is_set():
                        data=stream.read(max(512,rate//20),exception_on_overflow=True)
                        if channels==2:data=audioop.tomono(data,2,0.5,0.5)
                        pending+=converter.push(data)
                        while len(pending)>=1024:
                            emit_frame(AudioFrame(self.session_id,source,offset,pending[:1024]))
                            pending=pending[1024:];offset+=512
                except Exception:
                    if not self.stop_event.is_set():emit_health(dict(stage='gap',source=source))
                finally:
                    if stream:stream.close()
            thread=threading.Thread(target=capture,daemon=True);self.threads.append(thread);thread.start()
        if not devices:raise RuntimeError('Нет доступных устройств WASAPI.')

    def stop(self):
        self.stop_event.set()
        for thread in self.threads:thread.join(timeout=3)
        if self.pa:self.pa.terminate()
