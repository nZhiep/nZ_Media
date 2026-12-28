"""Optional, offline Piper alignment exporter for nZ_Media A5. One short utterance per file."""
import argparse
import json
from pathlib import Path
import wave
import numpy as np
from piper_tts import PiperVoice
from piper_tts.config import SynthesisConfig

def load_voice(path):
    voice = PiperVoice.load(str(path))
    if len(voice.session.get_outputs()) == 1:
        # Older VITS exports keep the duration tensor inside the graph. Only expose
        # it on a temporary in-memory copy if the expected duration path exists.
        import onnx
        import onnxruntime as ort
        graph = onnx.load(str(path))
        nodes = graph.graph.node
        candidates = [n.output[0] for n in nodes if n.op_type == 'Ceil' and
                      {'CumSum', 'ReduceSum'} <= {a.op_type for a in nodes if n.output[0] in a.input}]
        if len(candidates) != 1:
            raise ValueError('Không nhận diện được đầu ra thời lượng. Dùng mốc tay.')
        graph.graph.output.append(onnx.helper.make_tensor_value_info(
            candidates[0], onnx.TensorProto.FLOAT, [1, 1, None]))
        voice.session = ort.InferenceSession(graph.SerializeToString(), providers=['CPUExecutionProvider'])
    return voice

def synth(voice, text, length=1.0):
    cfg = SynthesisConfig(length_scale=length, noise_scale=0., noise_w_scale=0.)
    chunks = list(voice.synthesize(text, syn_config=cfg, include_alignments=True))
    if not chunks:
        raise ValueError('Không có tiếng.')
    rate = chunks[0].sample_rate
    parts, phones = [], []
    pos = 0
    for c in chunks:
        aligns = c.phoneme_alignments
        if not aligns or sum(p.num_samples for p in aligns) != len(c.audio_int16_array):
            raise ValueError('Mốc âm vị không khớp số mẫu, cần kiểm tra mô hình.')
        parts.append(c.audio_int16_array)
        for p in aligns:
            stop = pos + int(p.num_samples)
            phones.append((p.phoneme, pos / rate, stop / rate))
            pos = stop
    return rate, np.concatenate(parts), phones

def features(x, rate):
    from scipy.signal import resample_poly
    from scipy.fft import dct
    x = resample_poly(x.astype(float), 16000, rate)
    x /= max(np.abs(x).max(), 1e-8)
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x,200),401)[::160]
    power = abs(np.fft.rfft(frames * np.hanning(401), n=512)) ** 2
    hz = np.linspace(0,8000,257)
    edges = np.geomspace(760,8400,34)-700
    bands = np.array([np.maximum(0,np.minimum((hz-l)/(c-l),(r-hz)/(r-c)))
                      for l,c,r in zip(edges,edges[1:],edges[2:])])
    coeff = dct(np.log(1e-6 + power @ bands.T), norm='ortho', axis=1)[:,:14]
    return (coeff - coeff.mean(0)) / np.maximum(coeff.std(0),0.01)

def match(reference, sr, target, tr):
    """Dynamic time warping on cepstral features. Requires the same words in the same order."""
    from scipy.spatial.distance import cdist
    if min(len(reference)/sr, len(target)/tr) < .1 or max(len(reference)/sr, len(target)/tr) > 15:
        raise ValueError('Căn chỉnh từng câu từ 0,1 đến 15 giây.')
    if not np.any(target):
        raise ValueError('Tệp đích im lặng.')
    cost = cdist(features(reference,sr), features(target,tr))
    n,m = cost.shape
    acc = np.full((n+1,m+1),np.inf)
    acc[0,0] = 0.
    for i in range(1,n+1):
        for j in range(1,m+1):
            acc[i,j] = cost[i-1,j-1]+min(acc[i-1,j-1],acc[i-1,j]+1.5,acc[i,j-1]+1.5)
    i,j = n,m
    mapped = [[] for _ in range(n)]
    while i and j:
        mapped[i-1].append((j-1)/100)
        step = np.argmin([acc[i-1,j-1],acc[i-1,j]+1.5,acc[i,j-1]+1.5])
        i -= int(step != 2)
        j -= int(step != 1)
    times = np.maximum.accumulate([np.median(v) for v in mapped])
    return lambda t: float(np.interp(t,np.arange(n)/100,times))

def to_marks(phones, duration, warp=lambda t:t):
    # Tone digits, stress and length tokens belong to the surrounding sound.
    # Leave all unclassified phones to NZM's adaptive amplitude track.
    raw = []
    for symbol,start,end in phones:
        if symbol in 'ːˈˌ123456ɜ̪̃' and raw and raw[-1][0] not in ' ^$':
            raw[-1][2] = end
        else:
            raw.append([symbol,start,end])
    marks = []
    limit = int(duration * 1e6)
    for sym,a,b in raw:
        if sym in ('m','b','p','ɓ'): shape = 'closed'
        elif sym in ('o','ɔ','u','w','ʊ'): shape = 'round'
        elif sym in ('i','e','ɪ','j','ɛ'): shape = 'flat'
        elif sym in ('a','ɑ','æ','ɐ'): shape = 'open'
        else: continue
        start = max(0,round(warp(a)*1e6))
        end = min(limit,round(warp(b)*1e6))
        if end-start < 28000: continue
        if marks and marks[-1]['shape']==shape and marks[-1]['end']==start/1e6:
            marks[-1]['end']=end/1e6
        else:
            marks.append(dict(start=start/1e6,end=end/1e6,shape=shape))
    return marks

def export(voice, text, wav, output, length=1., generate=False):
    rate, audio, phones = synth(voice,text,length)
    if generate:
        if wav.exists(): raise FileExistsError(wav)
        with wave.open(str(wav),'wb') as f:
            f.setparams((1,2,rate,0,'NONE','NONE'))
            f.writeframes(audio.tobytes())
        aligned = to_marks(phones,len(audio)/rate)
    else:
        from scipy.io.wavfile import read
        tr, target = read(str(wav))
        if target.ndim > 1: target = target.mean(1)
        aligned = to_marks(phones,len(target)/tr,match(audio,rate,target,tr))
    if not aligned: raise ValueError('Không có mốc đủ tin cậy. Hãy dùng mốc tay.')
    with output.open('x',encoding='utf8') as f:
        json.dump(dict(version=1,manual=[],aligned=aligned),f,indent=2)
        f.write('\n')

if __name__ == '__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--model',type=Path,required=True)
    ap.add_argument('--wav',type=Path,required=True)
    ap.add_argument('--text',required=True)
    ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--generate',action='store_true',help='Synthesize a new WAV instead of aligning to an existing file.')
    ap.add_argument('--length',type=float,default=1.)
    args=ap.parse_args()
    if args.out.exists(): ap.error('Tệp mốc đã tồn tại. Chọn tên mới để giữ mốc tay.')
    if not 0.5 <= args.length <= 2: ap.error('length ngoài khoảng 0.5-2.0')
    export(load_voice(args.model),args.text,args.wav,args.out,args.length,args.generate)
