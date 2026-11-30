import unittest
from live_audio import AudioFrame, LiveChunker, StreamResampler


class AudioTests(unittest.TestCase):
    def test_short_reply_kept_and_chunk_before_stop(self):
        chunker=LiveChunker('s',probability=lambda data:1 if any(data) else 0)
        chunks=[]
        for i in range(42):
            pcm=(b'\x10\x00' if i<5 else b'\x00\x00')*512
            chunks+=chunker.push(AudioFrame('s','mic',i*512,pcm))
        self.assertEqual(len(chunks),1);self.assertTrue(chunks[0].utterance_end)
        self.assertGreater(len(chunks[0].pcm16),1536*2)

    def test_long_monologue_is_bounded(self):
        chunker=LiveChunker('s',probability=lambda data:1)
        chunks=[]
        for i in range(800):chunks+=chunker.push(AudioFrame('s','mic',i*512,b'\x10\x00'*512))
        chunks+=chunker.flush()
        self.assertTrue(chunks)
        self.assertTrue(all(len(c.pcm16)<=20*16000*2 for c in chunks))
        self.assertTrue(all(a.start_sample+len(a.pcm16)//2==b.start_sample for a,b in zip(chunks,chunks[1:])))

    def test_resampling_preserves_clock(self):
        resampler=StreamResampler(48000)
        output=b''.join(resampler.push(b'\x00\x00'*4800) for _ in range(100))
        self.assertLessEqual(abs(len(output)//2-160000),1)
