from pathlib import Path
import subprocess
import unittest


class TestFrontendDspWithNode(unittest.TestCase):
    def test_speech_mask_and_worklets_in_node(self):
        html_path = Path(__file__).resolve().parent.parent / "spectrogram_player.html"
        js_harness = r"""
const fs = require('fs');
const assert = require('assert');
const html = fs.readFileSync(process.argv[1], 'utf8');

// 1. Extract SpeechHighlightDSP
const speechMatch = html.match(/const SpeechHighlightDSP = \(\(\) => \{[\s\S]*?\}\)\(\);/);
assert(speechMatch, 'SpeechHighlightDSP block not found');
const SpeechHighlightDSP = new Function(speechMatch[0] + '\nreturn SpeechHighlightDSP;')();

// Synthetic 48-col x 512-bin spectrogram (nyquist=24000 -> 46.875 Hz/bin) with 150Hz harmonic comb in cols 16..32
const cols = 48, bins = 512, nyquist = 24000;
const db = new Float32Array(cols * bins).fill(-110);
const hzPerBin = nyquist / bins;
for (let c = 16; c <= 32; c++) {
  for (let h = 2; h <= 16; h++) {
    const k = Math.round((h * 150) / hzPerBin);
    if (k < bins) db[c * bins + k] = -18;
  }
}
const mask = SpeechHighlightDSP.computeSpeechMask(db, cols, bins, nyquist, {
  threshold: 0.35,
  whisperSensitivity: 0.6,
  peakTightness: 0.65,
  noiseSubtraction: 0.55
});
assert.strictEqual(mask.length, cols * bins);
const k600 = Math.round(600 / hzPerBin);
assert(mask[24 * bins + k600] > 50, 'Expected speech harmonic mask > 50 at 600 Hz');
assert.strictEqual(mask[2 * bins + k600], 0, 'Expected silence mask == 0');

// 1b. Test SpeechHighlightDSP.estimateNoiseFloor & refNoiseFloorDb
assert.strictEqual(SpeechHighlightDSP.estimateNoiseFloor(db, 3, bins, nyquist), null);
const silentDb = new Float32Array(12 * bins).fill(-150);
assert.strictEqual(SpeechHighlightDSP.estimateNoiseFloor(silentDb, 12, bins, nyquist), null);

// Matrix with silent intro (cols 0..7 at -150 dB) and active noise floor (-90 dB) + speech (cols 16..32)
const mixedDb = new Float32Array(cols * bins).fill(-90);
for (let c = 0; c < 8; c++) mixedDb.fill(-150, c * bins, (c + 1) * bins);
for (let c = 16; c <= 32; c++) {
  for (let h = 2; h <= 16; h++) {
    const k = Math.round((h * 150) / hzPerBin);
    if (k < bins) mixedDb[c * bins + k] = -18;
  }
}
const refFloor = SpeechHighlightDSP.estimateNoiseFloor(mixedDb, cols, bins, nyquist);
assert(refFloor instanceof Float32Array && refFloor.length === bins, 'Expected valid reference noise floor');
assert(refFloor[k600] > -100 && refFloor[k600] < -80, 'Silent intro should not poison noise floor');

const zoomMask = SpeechHighlightDSP.computeSpeechMask(
  mixedDb.slice(16 * bins, 32 * bins),
  16,
  bins,
  nyquist,
  { threshold: 0.35, whisperSensitivity: 0.6, peakTightness: 0.65, noiseSubtraction: 0.55 },
  refFloor
);
assert(zoomMask[8 * bins + k600] > 40, 'Expected zoomed speech mask > 40 with refFloor');

// 2. Test SpectralDenoiserProcessor & WsolaPitchCompensator worklets
const denoiseMatch = html.match(/const DENOISE_WORKLET_CODE = `([\s\S]*?)`;/);
const pitchMatch = html.match(/const PITCH_SHIFTER_WORKLET_CODE = `([\s\S]*?)`;/);
assert(denoiseMatch && pitchMatch, 'Worklet code blocks not found');

const registered = {};
global.AudioWorkletProcessor = class {
  constructor() { this.port = { onmessage: null, postMessage: () => {} }; }
};
global.registerProcessor = (name, cls) => { registered[name] = cls; };

new Function(denoiseMatch[1])();
new Function(pitchMatch[1])();

// Test denoiser bypass -> active -> bypass -> active (no NaN, no stale ring)
const denoiser = new registered['spectral-denoiser']();
const inBlock = new Float32Array(128).fill(0.25);
const outBlock = new Float32Array(128);
denoiser.process([[inBlock]], [[outBlock]], { denoise: [0.0] });
assert(Math.abs(outBlock[0] - 0.25) < 1e-6);
denoiser.process([[inBlock]], [[outBlock]], { denoise: [0.8] });
for (let i = 0; i < 128; i++) assert(Number.isFinite(outBlock[i]));
denoiser.process([[new Float32Array(128)]], [[outBlock]], { denoise: [0.0] });
assert.strictEqual(outBlock[0], 0);

// Stereo 2048-pt denoiser stability & noise suppression check over 40 blocks (5120 samples)
const stereoDenoiser = new registered['spectral-denoiser']();
const inL = new Float32Array(128), inR = new Float32Array(128);
const outL = new Float32Array(128), outR = new Float32Array(128);
let lcg = 1337;
const rand = () => { lcg = (lcg * 1664525 + 1013904223) >>> 0; return (lcg / 4294967296) * 2 - 1; };
for (let blk = 0; blk < 40; blk++) {
  for (let i = 0; i < 128; i++) {
    const n = blk * 128 + i;
    const tone = 0.25 * Math.sin(2 * Math.PI * 220 * n / 48000);
    const noise = 0.04 * rand();
    inL[i] = tone + noise;
    inR[i] = tone + noise;
  }
  stereoDenoiser.process([[inL, inR]], [[outL, outR]], { denoise: [0.75] });
  for (let i = 0; i < 128; i++) {
    assert(Number.isFinite(outL[i]) && Math.abs(outL[i]) <= 2.0);
    assert(Number.isFinite(outR[i]) && Math.abs(outR[i]) <= 2.0);
  }
}

// Test WSOLA at extreme 0.25x speed (pitchRatio = 4.0) for 4096 samples: no NaN or explosion
const wsola = new registered['wsola-pitch-compensator']();
const sineBlock = new Float32Array(128);
for (let blk = 0; blk < 32; blk++) {
  for (let i = 0; i < 128; i++) sineBlock[i] = Math.sin(2 * Math.PI * 440 * (blk * 128 + i) / 48000);
  wsola.process([[sineBlock]], [[outBlock]], { pitchRatio: [4.0] });
  for (let i = 0; i < 128; i++) {
    assert(Number.isFinite(outBlock[i]) && Math.abs(outBlock[i]) <= 2.0);
  }
}
console.log('NODE_DSP_TESTS_OK');
"""
        proc = subprocess.run(
            ["node", "-e", js_harness, str(html_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertIn("NODE_DSP_TESTS_OK", proc.stdout)

    def test_export_parity_roi_mask_and_audio_resume_in_node(self):
        html_path = Path(__file__).resolve().parent.parent / "spectrogram_player.html"
        js_harness = r"""
const fs = require('fs');
const assert = require('assert');
const html = fs.readFileSync(process.argv[1], 'utf8');

function extractBlock(re, label) {
  const m = html.match(re);
  assert(m, 'Missing block: ' + label);
  return m[0];
}

function extractFn(name) {
  const re = new RegExp('\\n      (?:async )?function ' + name + '\\([\\s\\S]*?\\n      \\}');
  return extractBlock(re, name).trim();
}

const channelModesCode = extractBlock(/const CHANNEL_MODES = \[[^\]]*\];/, 'CHANNEL_MODES');
const eqBandsCode = extractBlock(/const EQ_BANDS = \[[\s\S]*?\];/, 'EQ_BANDS');
const denoiseWorkletBlock = extractBlock(/const DENOISE_WORKLET_CODE = `[\s\S]*?`;/, 'DENOISE_WORKLET_CODE');
const pitchWorkletBlock = extractBlock(/const PITCH_SHIFTER_WORKLET_CODE = `[\s\S]*?`;/, 'PITCH_SHIFTER_WORKLET_CODE');

const fnBlocks = [
  extractFn('computeDenoiseFilterParams'),
  extractFn('shouldEngageExportLimiter'),
  extractFn('getActiveSpectralSelection'),
  extractFn('applySpectralRoiMaskToChannels'),
  extractFn('runWorkletProcessorOffline'),
  extractFn('readSafeHttpErrorDetail'),
  extractFn('exportFilteredAudioWav'),
  extractFn('ensureAudioGraph'),
  extractFn('stopSourceNode'),
  extractFn('startPlayback')
].join('\n\n');

// Build a clean isolated evaluation scope inside a factory
const factoryCode = `
  let audioCtx = null;
  let chStereoIn = null, chSplitter = null, chMerger = null;
  let chGainLL = null, chGainRL = null, chGainLR = null, chGainRR = null;
  let hp1 = null, hp2 = null, lp1 = null, lp2 = null;
  let eqFilterNodes = [];
  let windHpFilter = null, hissShelfFilter = null, masterGain = null;
  let splitter = null, analyserL = null, analyserR = null;
  let meterDataL = null, meterDataR = null;
  let mediaElSource = null, preFilterAnalyser = null, preFilterFreqDb = null;
  let activeFftSize = 2048;
  const els = { streamAudio: { paused: true, pause() {}, play: async () => {}, addEventListener() {} } };
  const state = {
    audioBuffer: null,
    sampleRate: 48000,
    duration: 1.0,
    filename: 'TEST_CLIP.WAV',
    channelModeIdx: 0,
    isStreamMode: false,
    serverExportUrl: null,
    playbackToken: 0,
    isPlaying: false,
    currentTime: 0,
    bufferSource: null,
    playbackStartCtxTime: 0,
    playbackStartOffset: 0,
    volumePercent: 100,
    selection: null,
    spectral_selection: null,
    eqGains: [0, 0, 0, 0, 0, 0, 0, 0],
    denoiseNorm: 0,
    playbackSpeed: 1.0,
    playMode: 'OFF'
  };
  const toasts = [];
  function showToast(msg) { toasts.push(msg); }
  function applyChannelRouting() {}
  function applyBandpassFilters() {}
  function applyEqParams() {}
  function applyDenoiseParams() {}
  function applySpeedParams() {}
  function initAudioWorklets() {}
  function updateTimeUI() {}
  function updateTransportVisuals() {}
  function handleNaturalTrackEnd() {}

  ${channelModesCode}
  ${eqBandsCode}
  ${denoiseWorkletBlock}
  ${pitchWorkletBlock}
  ${fnBlocks}

  return {
    state, toasts,
    computeDenoiseFilterParams,
    shouldEngageExportLimiter,
    getActiveSpectralSelection,
    applySpectralRoiMaskToChannels,
    runWorkletProcessorOffline,
    exportFilteredAudioWav,
    ensureAudioGraph,
    startPlayback,
    getAudioCtx: () => audioCtx
  };
`;

function goertzelAmp(samples, sr, hz) {
  const n = samples.length;
  const omega = 2 * Math.PI * hz / sr;
  const coeff = 2 * Math.cos(omega);
  let s1 = 0, s2 = 0;
  for (let i = 0; i < n; i++) {
    const s = samples[i] + coeff * s1 - s2;
    s2 = s1;
    s1 = s;
  }
  const p = Math.max(0, s2 * s2 + s1 * s1 - coeff * s1 * s2);
  return 2 * Math.sqrt(p) / n;
}

const env = new Function('window', 'document', 'URL', 'Blob', 'AudioWorkletNode', factoryCode);

(async () => {
  // Shared browser-like mocks
  const createdUrls = new Map();
  let urlSeq = 0;
  const downloads = [];
  let workletInstances = [];
  let compressorInstances = [];
  let offlineCtxRecords = [];
  let failAddModule = false;

  class MockBlob {
    constructor(parts, opts) { this.parts = parts; this.type = opts && opts.type; }
  }
  const MockURL = {
    createObjectURL: (blob) => { const u = 'blob:mock/' + (++urlSeq); createdUrls.set(u, blob); return u; },
    revokeObjectURL: (u) => { createdUrls.delete(u); }
  };
  const mockDoc = {
    createElement: () => ({ href: '', download: '', click() { downloads.push({ href: this.href, download: this.download }); } })
  };

  class MockAudioWorkletNode {
    constructor(ctx, name, opts) {
      this.ctx = ctx; this.name = name; this.opts = opts;
      this.parameters = new Map([
        ['denoise', { value: 0, setValueAtTime(v) { this.value = v; } }],
        ['pitchRatio', { value: 1, setValueAtTime(v) { this.value = v; } }]
      ]);
      workletInstances.push(this);
    }
    connect() {}
  }

  class MockOfflineAudioContext {
    constructor(numCh, length, sampleRate) {
      this.numberOfChannels = numCh;
      this.length = length;
      this.sampleRate = sampleRate;
      this.destination = { kind: 'destination' };
      this._src = null;
      this.addedModules = [];
      this.audioWorklet = {
        addModule: async (u) => {
          if (failAddModule) throw new Error('Blocked insecure context');
          this.addedModules.push(u);
        }
      };
      offlineCtxRecords.push(this);
    }
    createBuffer(numCh, len, sr) {
      const chs = Array.from({ length: numCh }, () => new Float32Array(len));
      return {
        numberOfChannels: numCh, length: len, sampleRate: sr,
        copyToChannel(arr, ch) { chs[ch].set(arr); },
        getChannelData(ch) { return chs[ch]; }
      };
    }
    createBufferSource() {
      const node = {
        buffer: null,
        playbackRate: { value: 1.0 },
        connect() {},
        start() {}
      };
      this._src = node;
      return node;
    }
    createGain() { return { gain: { value: 1 }, channelCount: 2, connect() {} }; }
    createChannelSplitter() { return { connect() {} }; }
    createChannelMerger() { return { connect() {} }; }
    createBiquadFilter() { return { type: '', Q: { value: 0 }, frequency: { value: 0 }, gain: { value: 0 }, connect() {} }; }
    createDynamicsCompressor() {
      const comp = {
        threshold: { value: 0 }, knee: { value: 0 }, ratio: { value: 0 },
        attack: { value: 0 }, release: { value: 0 }, connect() {}
      };
      compressorInstances.push(comp);
      return comp;
    }
    async startRendering() {
      const outL = new Float32Array(this.length);
      const outR = new Float32Array(this.length);
      const pitchConnected = workletInstances.some((w) => w.ctx === this && w.name === 'wsola-pitch-compensator');
      const offset = pitchConnected ? 8192 : 0;
      const srcBuf = this._src.buffer;
      const speed = this._src.playbackRate.value;
      const inL = srcBuf.getChannelData(0);
      const inR = srcBuf.numberOfChannels > 1 ? srcBuf.getChannelData(1) : inL;
      const usable = Math.min(this.length - offset, Math.ceil(inL.length / speed));
      for (let i = 0; i < usable; i++) {
        const idx = Math.min(inL.length - 1, Math.floor(i * speed));
        outL[offset + i] = inL[idx];
        outR[offset + i] = inR[idx];
      }
      return {
        getChannelData(c) { return c === 0 ? outL : outR; }
      };
    }
  }

  const events = [];
  class MockAudioContext {
    constructor() {
      this.state = 'suspended';
      this.currentTime = 0.0;
      this.sampleRate = 48000;
      this.destination = {};
    }
    async resume() {
      events.push('resume_called');
      await new Promise((r) => setTimeout(r, 15));
      this.state = 'running';
      this.currentTime = 0.42;
      events.push('resume_resolved');
    }
    createGain() { return { gain: { value: 1, setTargetAtTime() {} }, connect() {} }; }
    createChannelSplitter() { return { connect() {} }; }
    createChannelMerger() { return { connect() {} }; }
    createBiquadFilter() { return { type: '', Q: { value: 0 }, frequency: { value: 0, setTargetAtTime() {} }, gain: { value: 0, setTargetAtTime() {} }, connect() {} }; }
    createAnalyser() { return { fftSize: 512, frequencyBinCount: 256, smoothingTimeConstant: 0.25, connect() {} }; }
    createMediaElementSource() { return { connect() {} }; }
    createBufferSource() {
      return {
        buffer: null,
        playbackRate: { value: 1 },
        loop: false, loopStart: 0, loopEnd: 0,
        connect() {},
        start() { events.push('src_start'); },
        stop() {},
        disconnect() {}
      };
    }
  }

  const mockWin = {
    OfflineAudioContext: MockOfflineAudioContext,
    AudioContext: MockAudioContext
  };

  const app = env(mockWin, mockDoc, MockURL, MockBlob, MockAudioWorkletNode);

  // 1. computeDenoiseFilterParams parity
  const p0 = app.computeDenoiseFilterParams(0.0);
  assert.strictEqual(p0.windCutoffHz, 10);
  assert.strictEqual(p0.hissGainDb, 0);
  const pMid = app.computeDenoiseFilterParams(0.5);
  assert(Math.abs(pMid.windCutoffHz - 52.5) < 1e-6);
  assert.strictEqual(pMid.hissGainDb, 0);
  const pMax = app.computeDenoiseFilterParams(1.0);
  assert(Math.abs(pMax.windCutoffHz - 75) < 1e-6);
  assert(Math.abs(pMax.hissGainDb - (-15)) < 1e-6);

  // 2. shouldEngageExportLimiter predicate
  assert.strictEqual(app.shouldEngageExportLimiter(100, [0, -3, 0, 0, 0, 0, 0, 0]), false);
  assert.strictEqual(app.shouldEngageExportLimiter(101, [0, 0, 0, 0, 0, 0, 0, 0]), true);
  assert.strictEqual(app.shouldEngageExportLimiter(100, [0, 2.5, 0, 0, 0, 0, 0, 0]), true);

  // 3. applySpectralRoiMaskToChannels spectral isolation + DC rejection + immutability
  const sr = 48000;
  const nTest = 8192;
  const mixIn = new Float32Array(nTest);
  for (let i = 0; i < nTest; i++) {
    mixIn[i] = 0.5
      + 0.25 * Math.sin(2 * Math.PI * 300 * i / sr)
      + 0.25 * Math.sin(2 * Math.PI * 1500 * i / sr)
      + 0.25 * Math.sin(2 * Math.PI * 6000 * i / sr);
  }
  const origSnapshot = new Float32Array(mixIn);
  const masked = app.applySpectralRoiMaskToChannels([mixIn], sr, 800, 3000);
  assert.strictEqual(masked.length, 1);
  assert.notStrictEqual(masked[0], mixIn);
  for (let i = 0; i < nTest; i++) assert.strictEqual(mixIn[i], origSnapshot[i], 'Input array mutated');

  const interior = masked[0].subarray(1024, 7168);
  const a1500 = goertzelAmp(interior, sr, 1500);
  const a300 = goertzelAmp(interior, sr, 300);
  const a6000 = goertzelAmp(interior, sr, 6000);
  const dcMean = interior.reduce((acc, v) => acc + v, 0) / interior.length;
  assert(a1500 > 0.22 && a1500 < 0.28, '1500 Hz passband amplitude altered: ' + a1500);
  assert(20 * Math.log10((a300 + 1e-9) / 0.25) < -40, '300 Hz rejection < 40 dB: ' + a300);
  assert(20 * Math.log10((a6000 + 1e-9) / 0.25) < -40, '6000 Hz rejection < 40 dB: ' + a6000);
  assert(Math.abs(dcMean) < 1e-3, 'DC bin not zeroed: ' + dcMean);

  // 4. exportFilteredAudioWav end-to-end: speed=0.5, denoise=0.8, eq boost at vol=100
  const durSec = 0.5;
  const bufLen = Math.floor(sr * durSec);
  const chL = new Float32Array(bufLen);
  const chR = new Float32Array(bufLen);
  for (let i = 0; i < bufLen; i++) {
    const val = 0.3 * Math.sin(2 * Math.PI * 1500 * i / sr) + 0.3 * Math.sin(2 * Math.PI * 300 * i / sr);
    chL[i] = val;
    chR[i] = val;
  }
  app.state.audioBuffer = {
    sampleRate: sr,
    duration: durSec,
    length: bufLen,
    numberOfChannels: 2,
    getChannelData(c) { return c === 0 ? chL : chR; }
  };
  app.state.duration = durSec;
  app.state.sampleRate = sr;
  app.state.playbackSpeed = 0.5;
  app.state.denoiseNorm = 0.8;
  app.state.volumePercent = 100;
  app.state.eqGains = [0, 3.0, 0, 0, 0, 0, 0, 0];
  app.state.selection = null;
  app.state.spectral_selection = null;

  await app.exportFilteredAudioWav();
  assert.strictEqual(offlineCtxRecords.length, 1);
  const ctx1 = offlineCtxRecords[0];
  const expectedOutFrames = Math.ceil(bufLen / 0.5);
  assert.strictEqual(ctx1.length, expectedOutFrames + 8192);
  assert.strictEqual(ctx1._src.playbackRate.value, 0.5);
  assert(workletInstances.some((w) => w.name === 'spectral-denoiser'), 'Expected spectral-denoiser AudioWorkletNode');
  assert(workletInstances.some((w) => w.name === 'wsola-pitch-compensator'), 'Expected wsola-pitch-compensator AudioWorkletNode');
  assert.strictEqual(compressorInstances.length, 1, 'Expected DynamicsCompressorNode when EQ has positive boost');

  const dl1 = downloads[downloads.length - 1];
  assert(dl1.download.endsWith('_filtered.wav'));
  const wavBlob1 = createdUrls.get(dl1.href);
  const wavBytes1 = new Uint8Array(wavBlob1.parts[0]);
  const dv1 = new DataView(wavBytes1.buffer);
  assert.strictEqual(String.fromCharCode(...wavBytes1.slice(0, 4)), 'RIFF');
  assert.strictEqual(String.fromCharCode(...wavBytes1.slice(8, 12)), 'WAVE');
  assert.strictEqual(dv1.getUint32(40, true), expectedOutFrames * 4);

  // 4b. Fallback when addModule fails (denoiseNorm=0.7, speed=0.5, trimOffset=0)
  failAddModule = true;
  workletInstances = [];
  compressorInstances = [];
  app.state.playbackSpeed = 0.5;
  app.state.denoiseNorm = 0.7;
  app.state.eqGains = [0, 0, 0, 0, 0, 0, 0, 0];
  app.state.selection = null;
  app.state.spectral_selection = null;

  await app.exportFilteredAudioWav();
  const dl2 = downloads[downloads.length - 1];
  assert(dl2.download.endsWith('_filtered.wav'));
  const wavBlob2 = createdUrls.get(dl2.href);
  const wavBytes2 = new Uint8Array(wavBlob2.parts[0]);
  const dv2 = new DataView(wavBytes2.buffer);
  assert.strictEqual(dv2.getUint32(40, true), expectedOutFrames * 4);
  assert.strictEqual(compressorInstances.length, 0, 'No limiter expected at 100% vol & 0dB EQ');
  assert.strictEqual(workletInstances.length, 0, 'No AudioWorkletNode expected when addModule fails');

  // 4c. state.spectral_selection ROI mask export isolation (t0=0.1..0.3, f0=800..3000)
  app.state.playbackSpeed = 1.0;
  app.state.denoiseNorm = 0.0;
  app.state.spectral_selection = { t0: 0.1, t1: 0.3, f0: 800, f1: 3000 };

  await app.exportFilteredAudioWav();
  const dl3 = downloads[downloads.length - 1];
  assert(dl3.download.endsWith('_bandpass.wav'));
  const wavBlob3 = createdUrls.get(dl3.href);
  const wavBytes3 = new Uint8Array(wavBlob3.parts[0]);
  const dv3 = new DataView(wavBytes3.buffer);
  const roiFrames = Math.ceil(0.3 * sr) - Math.floor(0.1 * sr);
  assert.strictEqual(dv3.getUint32(40, true), roiFrames * 4);

  const pcmSamples3 = new Float32Array(roiFrames);
  for (let i = 0; i < roiFrames; i++) {
    pcmSamples3[i] = dv3.getInt16(44 + i * 4, true) / 32768.0;
  }
  const mid3 = pcmSamples3.subarray(Math.floor(roiFrames * 0.2), Math.floor(roiFrames * 0.8));
  const out1500 = goertzelAmp(mid3, sr, 1500);
  const out300 = goertzelAmp(mid3, sr, 300);
  assert(out1500 > 0.15, 'Expected 1500 Hz in ROI WAV: ' + out1500);
  assert(out1500 > out300 * 30, 'Expected 300 Hz strongly attenuated in ROI WAV');

  // 5. ensureAudioGraph() / startPlayback() awaits audioCtx.resume() before capturing playbackStartCtxTime
  app.state.selection = null;
  app.state.spectral_selection = null;
  app.state.playbackSpeed = 1.0;
  await app.startPlayback(0);
  assert.deepStrictEqual(events, ['resume_called', 'resume_resolved', 'src_start']);
  assert(app.state.playbackStartCtxTime >= 0.42, 'Expected playbackStartCtxTime >= 0.42, got ' + app.state.playbackStartCtxTime);

  console.log('NODE_EXPORT_AND_RESUME_OK');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        proc = subprocess.run(
            ["node", "-e", js_harness, str(html_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertIn("NODE_EXPORT_AND_RESUME_OK", proc.stdout)

    def test_short_roi_dc_zeroing_and_spectral_selection_clearing_in_node(self):
        html_path = Path(__file__).resolve().parent.parent / "spectrogram_player.html"
        js_harness = r"""
const fs = require('fs');
const assert = require('assert');
const html = fs.readFileSync(process.argv[1], 'utf8');

function extractBlock(re, label) {
  const m = html.match(re);
  assert(m, 'Missing block: ' + label);
  return m[0];
}

function extractFn(name) {
  const re = new RegExp('\\n      (?:async )?function ' + name + '\\([\\s\\S]*?\\n      \\}');
  return extractBlock(re, name).trim();
}

const channelModesCode = extractBlock(/const CHANNEL_MODES = \[[^\]]*\];/, 'CHANNEL_MODES');
const eqBandsCode = extractBlock(/const EQ_BANDS = \[[\s\S]*?\];/, 'EQ_BANDS');
const denoiseWorkletBlock = extractBlock(/const DENOISE_WORKLET_CODE = `[\s\S]*?`;/, 'DENOISE_WORKLET_CODE');
const pitchWorkletBlock = extractBlock(/const PITCH_SHIFTER_WORKLET_CODE = `[\s\S]*?`;/, 'PITCH_SHIFTER_WORKLET_CODE');

const fnBlocks = [
  extractFn('computeDenoiseFilterParams'),
  extractFn('shouldEngageExportLimiter'),
  extractFn('getActiveSpectralSelection'),
  extractFn('applySpectralRoiMaskToChannels'),
  extractFn('clearSelection'),
  extractFn('applyBandpassFilters')
].join('\n\n');

const factoryCode = `
  let audioCtx = null;
  let hp1 = null, hp2 = null, lp1 = null, lp2 = null;
  const state = {
    audioBuffer: null,
    sampleRate: 48000,
    duration: 1.0,
    isPlaying: false,
    selection: null,
    spectral_selection: null,
    draftRect: null
  };
  function updateSelectionBadge() {}
  function startPlayback() {}
  function getLiveCurrentTime() { return 0; }
  ${channelModesCode}
  ${eqBandsCode}
  ${denoiseWorkletBlock}
  ${pitchWorkletBlock}
  ${fnBlocks}
  return { state, getActiveSpectralSelection, applySpectralRoiMaskToChannels, clearSelection };
`;

const app = new Function(factoryCode)();
const sr = 48000;

// 1. Short 64-sample ROI: finite output, unity fullband COLA
const short64 = new Float32Array(64).fill(0.5);
const full64 = app.applySpectralRoiMaskToChannels([short64], sr, 0, 24000);
assert(full64[0].every(Number.isFinite));
const maxErr = Math.max(...Array.from(full64[0], (v) => Math.abs(v - 0.5)));
assert(maxErr < 1e-5, '64-sample fullband COLA error: ' + maxErr);

// 2. DC bin zeroing at f0=100
const dcIn = new Float32Array(8192).fill(0.5);
const dcOut = app.applySpectralRoiMaskToChannels([dcIn], sr, 100, 4000);
const dcMean = Math.abs(dcOut[0].subarray(2048, 6144).reduce((a, b) => a + b, 0) / 4096);
assert(dcMean < 1e-3, 'DC residual too high at f0=100: ' + dcMean);

// 3. state.selection precedence and clearSelection() clearing both selection & spectral_selection
app.state.selection = { t0: 0.1, t1: 0.2, f0: 500, f1: 1000 };
app.state.spectral_selection = { t0: 0.2, t1: 0.3, f0: 2000, f1: 4000 };
assert.strictEqual(app.getActiveSpectralSelection().f0, 500);
app.clearSelection(false);
assert.strictEqual(app.state.selection, null);
assert.strictEqual(app.state.spectral_selection, null, 'clearSelection() must also clear state.spectral_selection');
assert.strictEqual(app.getActiveSpectralSelection(), null);

console.log('FRONTEND_EDGE_REGRESSION_OK');
"""
        proc = subprocess.run(
            ["node", "-e", js_harness, str(html_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertIn("FRONTEND_EDGE_REGRESSION_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
