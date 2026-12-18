"""Optional offline ASR fixture. Never point this at caller recordings.
Use Python 3.11, PocketSphinx 5.0.4 and locally synthesised mono WAVs.
The constrained grammar exercises transport and correction, not open dictation accuracy.
"""
import audioop
import json
from pathlib import Path
import random
import sys
import time
import wave

from pocketsphinx import Decoder

PHRASES = ['call me back','no my name is maya','yes','monthly subscriptions',
           'what is included in each','where do i buy it']


def pcm(path):
    with wave.open(str(path)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth()) == (1,2)
        return audioop.ratecv(wav.readframes(wav.getnframes()),2,1,wav.getframerate(),16000,None)[0]


def main(folder):
    samples = [pcm(folder / f'quality-{i}.wav') for i in range(8)]
    decoder = Decoder(loglevel='ERROR')
    decoder.add_jsgf_string('fixture', '#JSGF V1.0; grammar fixture; public <turn> = '
                            + ' | '.join(PHRASES+['no','stop','cancel','call later']) + ';')
    decoder.activate_search('fixture')
    rng = random.Random(8)
    for mode in ('clean','noise','overlap'):
        results, durations = [], []
        for speech in samples[:len(PHRASES)]:
            if mode == 'noise':
                noise = rng.randbytes(len(speech))
                speech = audioop.add(speech, audioop.mul(noise,2,0.015),2)
            if mode == 'overlap':
                other = samples[-1][:min(len(speech),12800)]
                speech = audioop.add(speech,audioop.mul(other,2,0.4).ljust(len(speech),b'\0'),2)
            before = time.perf_counter()
            decoder.start_utt()
            decoder.process_raw(speech,False,True)
            decoder.end_utt()
            results.append(decoder.hyp().hypstr if decoder.hyp() else '')
            durations.append(round(1000*(time.perf_counter()-before)))
        print(mode,results,durations)
        if mode=='clean':
            (folder/'fixture-transcripts.json').write_text(json.dumps(results))
    print('disclosure seconds',len(samples[6])/32000)


if __name__=='__main__':
    main(Path(sys.argv[1]))
