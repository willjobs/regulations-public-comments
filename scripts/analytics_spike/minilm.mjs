// Reuse one tokenizer and ONNX session for the worker lifetime.
export async function loadMiniLM() {
  const {AutoModel, AutoTokenizer, Tensor, env, mean_pooling} =
    await import("./transformers/transformers.js");
  env.allowRemoteModels = false;
  env.allowLocalModels = true;
  env.localModelPath = "/model/";
  env.useBrowserCache = false;
  env.backends.onnx.wasm.numThreads = 1;
  env.backends.onnx.wasm.wasmPaths = "/transformers/";
  const tokenizer = await AutoTokenizer.from_pretrained("minilm");
  const model = await AutoModel.from_pretrained("minilm", {device: "wasm", dtype: "q8"});

  async function embed(text, checkpoint = async () => {}) {
    const ids = tokenizer.encode(text, {add_special_tokens: false});
    if (!ids.length) throw new Error("Text has no model tokens");
    const sum = new Float64Array(384);
    let passages = 0;
    for (let start = 0; start < ids.length; start += 222) {
      const chunk = ids.slice(start, start + 254);
      const input = [101, ...chunk, 102];
      const shape = [1, input.length];
      const mask = new Tensor("int64", new BigInt64Array(input.length).fill(1n), shape);
      const output = await model({
        input_ids: new Tensor("int64", BigInt64Array.from(input, BigInt), shape),
        attention_mask: mask,
        token_type_ids: new Tensor("int64", new BigInt64Array(input.length), shape),
      });
      const values = mean_pooling(output.last_hidden_state, mask).data;
      const norm = Math.hypot(...values);
      for (let i = 0; i < values.length; ++i) sum[i] += values[i] / norm;
      passages++;
      await checkpoint();
      if (start + 254 >= ids.length) break;
    }
    const norm = Math.hypot(...sum);
    return {vector: Float32Array.from(sum, value => value / norm), tokenCount: ids.length, passages};
  }

  return {embed};
}
