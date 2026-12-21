import { execFileSync } from 'node:child_process'
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  readdirSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const web = fileURLToPath(new URL('../', import.meta.url))
const runtime = join(web, 'public', 'runtime')
const pyodide = join(web, 'node_modules', 'pyodide')
mkdirSync(runtime, { recursive: true })
const lock = JSON.parse(readFileSync(join(pyodide, 'pyodide-lock.json'), 'utf8'))
for (const name of [
  'pyodide.mjs',
  'pyodide.asm.js',
  'pyodide.asm.wasm',
  'pyodide-lock.json',
  'python_stdlib.zip',
]) {
  copyFileSync(join(pyodide, name), join(runtime, name))
}
const packages = ['sqlite3', 'micropip', 'requests', 'tzdata', 'numpy', 'scikit-learn']
const prepared = new Set()

function download(url, name) {
  const destination = join(runtime, name)
  if (existsSync(destination)) return
  execFileSync('curl', ['-fsSL', '--retry', '2', url, '-o', destination + '.part'], { stdio: 'inherit' })
  renameSync(destination + '.part', destination)
}

function prepare(name) {
  if (prepared.has(name)) return
  prepared.add(name)
  const entry = lock.packages[name]
  entry.depends.forEach(prepare)
  download('https://cdn.jsdelivr.net/pyodide/v0.28.3/full/' + entry.file_name, entry.file_name)
}
packages.forEach(prepare)

const requests = 'requests-2.32.5-py3-none-any.whl'
if (!existsSync(join(runtime, requests))) {
  const metadata = JSON.parse(execFileSync('curl', ['-fsSL', 'https://pypi.org/pypi/requests/2.32.5/json']))
  download(metadata.urls.find((asset) => asset.filename === requests).url, requests)
}
const wheels = join(web, '..', 'build', 'explorer-wheel')
execFileSync('uv', ['build', '--wheel', '--out-dir', wheels], { cwd: join(web, '..'), stdio: 'inherit' })
const wheelBuild = readdirSync(wheels).filter((name) => name.endsWith('.whl'))
if (wheelBuild.length !== 1)
  throw new Error('Expected one built package wheel. Clear build/explorer-wheel before rebuilding.')
const [wheel] = wheelBuild
copyFileSync(join(wheels, wheel), join(runtime, wheel))
writeFileSync(join(runtime, 'manifest.json'), JSON.stringify({ wheel, requests, packages }))

const model = join(runtime, 'models', 'minilm')
mkdirSync(join(model, 'onnx'), { recursive: true })
const modelSource =
  'https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9/'
for (const asset of ['config.json', 'tokenizer_config.json', 'tokenizer.json', 'onnx/model_quantized.onnx']) {
  download(modelSource + asset, 'models/minilm/' + asset)
}
const transformers = join(web, 'node_modules', '@huggingface', 'transformers', 'dist')
for (const name of [
  'transformers.js',
  'ort-wasm-simd-threaded.jsep.mjs',
  'ort-wasm-simd-threaded.jsep.wasm',
]) {
  copyFileSync(join(transformers, name), join(runtime, name))
}
