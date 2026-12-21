import type * as Transformers from '@huggingface/transformers'

export interface Passage {
  variant_id: string
  start: number
  end: number
}

export async function loadInference(runtime: string) {
  const url = runtime + 'transformers.js'
  const { AutoModel, AutoTokenizer, Tensor, env, mean_pooling }: typeof Transformers = await import(
    /* @vite-ignore */ url
  )
  env.allowRemoteModels = false
  env.allowLocalModels = true
  env.localModelPath = runtime + 'models/'
  env.backends.onnx.wasm!.numThreads = 1
  env.backends.onnx.wasm!.wasmPaths = runtime
  const tokenizer = await AutoTokenizer.from_pretrained('minilm')
  const model = await AutoModel.from_pretrained('minilm', { device: 'wasm', dtype: 'q8' })

  // MiniLM BERT windows match the native ChunkSettings. Transformers.js does
  // not return offsets, so align windows to source spans and verify token IDs.
  function windows(text: string, sourceOffsets: boolean) {
    const options = { add_special_tokens: false }
    const ids = tokenizer.encode(text, options)
    const spans: { start: number; end: number }[] = []
    if (sourceOffsets && ids.length <= 254 && ids.length) {
      const length = Array.from(text).length
      spans.push(...ids.map(() => ({ start: 0, end: length })))
    } else if (sourceOffsets) {
      const charOffsets = new Map<number, number>()
      let utf16 = 0
      let codePoint = 0
      for (const character of text) {
        charOffsets.set(utf16, codePoint++)
        utf16 += character.length
      }
      charOffsets.set(utf16, codePoint)
      let cursor = 0
      for (const match of text.matchAll(
        /[^\s\p{P}\x21-\x2f\x3a-\x40\x5b-\x60\x7b-\x7e\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+|[^\s]/gu,
      )) {
        const piece = tokenizer.encode(match[0], options)
        const start = charOffsets.get(match.index)!
        const end = charOffsets.get(match.index + match[0].length)!
        for (const id of piece) {
          if (ids[cursor++] !== id) throw new Error('Cannot align model tokens to original text.')
          spans.push({ start, end })
        }
      }
      if (cursor !== ids.length) throw new Error('Cannot align model tokens to original text.')
    }
    const result = []
    for (let start = 0; start < ids.length; start += 222) {
      const end = Math.min(start + 254, ids.length)
      result.push({
        ids: [101, ...ids.slice(start, end), 102],
        start: spans[start]?.start ?? 0,
        end: spans[end - 1]?.end ?? 0,
      })
      if (end === ids.length) break
    }
    return result
  }

  async function encode(ids: number[]) {
    const shape = [1, ids.length]
    const mask = new Tensor('int64', new BigInt64Array(ids.length).fill(1n), shape)
    const input = new Tensor('int64', BigInt64Array.from(ids, BigInt), shape)
    const types = new Tensor('int64', new BigInt64Array(ids.length), shape)
    const output = await model({ input_ids: input, attention_mask: mask, token_type_ids: types })
    const pooled = mean_pooling(output.last_hidden_state, mask)
    try {
      const values = pooled.data as Float32Array
      const norm = Math.hypot(...values)
      return Float32Array.from(values, (value) => value / norm)
    } finally {
      input.dispose()
      types.dispose()
      mask.dispose()
      pooled.dispose()
      output.last_hidden_state.dispose()
    }
  }

  async function query(text: string) {
    const sum = new Float64Array(384)
    const chunks = windows(text, false)
    if (!chunks.length) return
    for (const chunk of chunks) {
      const vector = await encode(chunk.ids)
      for (let i = 0; i < sum.length; i++) sum[i] += vector[i]
    }
    const norm = Math.hypot(...sum)
    return Float32Array.from(sum, (value) => value / norm)
  }

  return { windows, encode, query }
}
