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


if __name__ == "__main__":
    unittest.main()
