# On-device microphone (web/static/mic/)

Rebuild (from the repo root): `cd web/mic_src && npm install && npx esbuild entry.ts --bundle --format=esm --minify --target=es2020 --outfile=../static/mic/mic.js && npx esbuild worker.ts --bundle --format=esm --minify --target=es2020 --outfile=../static/mic/mic-worker.js`

The learner's speech becomes text inside their browser (Whisper base, ONNX, via Transformers.js 4.3.2 in a Web Worker;
WebGPU with 16-bit weights when the GPU supports them, else WebAssembly with 8-bit weights). No audio is uploaded to our
server or anyone else's. What IS downloaded, once, on the learner's first tap of the mic, then kept in the browser Cache:
the model files from the Hugging Face CDN (huggingface.co, served from cdn.hf.co) and the ONNX Runtime .wasm from
cdn.jsdelivr.net. Those hosts see the learner's IP address and the file names, as for any CDN file. Mandarin output is
converted to simplified characters (opencc-js t2cn). `web/static/mic/test.html` is a test page (?device=&model=&dtype=&lang=).
