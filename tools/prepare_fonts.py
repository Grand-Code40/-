"""Fetch a pinned OFL-licensed IBM Plex subset into the application folder."""
from concurrent.futures import ThreadPoolExecutor
import base64
import hashlib
import json
from pathlib import Path
import struct
import time
import urllib.request

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime_paths import HOME as ROOT
REVISION='71f558992315a12ca1f06a2215d57962a1992162'
DIRECTORY='packages/plex-sans/fonts/complete/ttf/'
FILES={f'IBMPlexSans-{weight}.ttf':DIRECTORY+f'IBMPlexSans-{weight}.ttf' for weight in ('Regular','Medium','SemiBold')}
FILES['LICENSE.txt']='LICENSE.txt'


def font_family(data):
    count=struct.unpack_from('>H',data,4)[0]
    for index in range(count):
        tag,_,offset,_=struct.unpack_from('>4sIII',data,12+index*16)
        if tag==b'name':
            _,records,strings=struct.unpack_from('>HHH',data,offset)
            for n in range(records):
                platform,_,language,name,length,relative=struct.unpack_from('>HHHHHH',data,offset+6+n*12)
                if platform==3 and name==1 and language==0x409:
                    return data[offset+strings+relative:offset+strings+relative+length].decode('utf-16-be')
    raise ValueError('No Windows font family in font file')


def main():
    destination=ROOT/'app/assets/fonts'
    destination.mkdir(parents=True,exist_ok=True)
    manifest_path=destination/'manifest.json'
    if manifest_path.exists():
        old=json.loads(manifest_path.read_text(encoding='utf-8'))
        if old['revision']==REVISION and all((destination/f['name']).is_file() and hashlib.sha256((destination/f['name']).read_bytes()).hexdigest()==f['sha256'] for f in old['files']):
            print('IBM Plex fonts already verified.')
            return
    def fetch(item):
        name,relative=item
        url=f'https://raw.githubusercontent.com/IBM/plex/{REVISION}/{relative}'
        # GitHub's JSON API avoids the raw CDN when that route stalls.
        api=f'https://api.github.com/repos/IBM/plex/contents/{relative}?ref={REVISION}'
        for attempt in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(api,headers={'User-Agent':'LocalTranscriber/1.0'}),timeout=45) as response:
                    blob=json.load(response)
                data=base64.b64decode(blob['content'])
                assert hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()==blob['sha']
                break
            except Exception:
                if attempt==3:
                    raise
                time.sleep(2)
        if name.endswith('.ttf') and data[:4]!=b'\x00\x01\x00\x00':
            raise ValueError('Not a TrueType font')
        if name=='LICENSE.txt' and b'SIL OPEN FONT LICENSE' not in data:
            raise ValueError('Missing font license')
        (destination/name).write_bytes(data)
        return {'name':name,'url':url,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),
                'family':font_family(data) if name.endswith('.ttf') else None}
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(fetch,FILES.items()))
    manifest_path.write_text(json.dumps({'revision':REVISION,'license':'OFL-1.1','files':results},indent=2),encoding='utf-8')
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
