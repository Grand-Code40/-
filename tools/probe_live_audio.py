import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from live_audio import AudioCapture,LiveChunker


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--temp',type=Path,required=True)
    parser.add_argument('--seconds',type=float,default=8);args=parser.parse_args()
    counts={};health=[];chunks=[];chunker=LiveChunker('probe')
    def frame(f):
        counts[f.source]=counts.get(f.source,0)+len(f.pcm16)//2
        chunks.extend(dict(source=c.source,start=c.start_sample,samples=len(c.pcm16)//2) for c in chunker.push(f))
    capture=AudioCapture('probe')
    try:capture.start(frame,health.append);time.sleep(args.seconds)
    finally:capture.stop()
    report=dict(samples=counts,health=health,chunks=chunks)
    args.temp.mkdir(parents=True,exist_ok=True)
    (args.temp/'audio-probe.json').write_text(json.dumps(report),encoding='utf-8');print(json.dumps(report))


if __name__=='__main__':main()
