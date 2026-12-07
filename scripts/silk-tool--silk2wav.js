// silk2wav.js - SILK 音频转 WAV（微信语音解码）
// 用法: node silk2wav.js <input.silk> <output.wav> [sampleRate]
// 微信语音头带 0x02 标志字节；采样率默认 24000，解码失败自动穷举常见采样率

const { decode } = require('silk-wasm');
const fs = require('fs');

const [,, input, output, rateArg] = process.argv;
if (!input || !output) {
    console.error('usage: node silk2wav.js <input.silk> <output.wav> [sampleRate]');
    process.exit(2);
}

// 注: 微信silk带0x02前缀,silk-wasm原生支持(其getDuration按 getUint8(0)===2 判定),不要去掉
const silk = fs.readFileSync(input);

const rates = rateArg ? [parseInt(rateArg, 10)] : [24000, 16000, 12000, 8000, 32000, 44100, 48000];

(async () => {
    for (const sr of rates) {
        try {
            const { data, duration } = await decode(silk, sr);
            const pcm = Buffer.from(data.buffer || data);
            const wav = Buffer.alloc(44 + pcm.length);
            wav.write('RIFF', 0); wav.writeUInt32LE(36 + pcm.length, 4); wav.write('WAVE', 8);
            wav.write('fmt ', 12); wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20);
            wav.writeUInt16LE(1, 22); wav.writeUInt32LE(sr, 24); wav.writeUInt32LE(sr * 2, 28);
            wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34); wav.write('data', 36);
            wav.writeUInt32LE(pcm.length, 40); pcm.copy(wav, 44);
            fs.writeFileSync(output, wav);
            console.log(JSON.stringify({ ok: true, duration_ms: duration, sample_rate: sr, wav: output }));
            return;
        } catch (e) { /* 尝试下一个采样率 */ }
    }
    console.error(JSON.stringify({ ok: false, error: 'decode failed for all sample rates' }));
    process.exit(1);
})();
