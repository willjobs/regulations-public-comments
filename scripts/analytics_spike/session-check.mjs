import {clearEmbeddings, restoreEmbeddings, saveEmbeddings} from "./session-cache.mjs";
import {AnalyticsWorkerClient} from "./session-client.mjs";

function check(condition, message) {
  if (!condition) throw new Error(message);
}

export async function checkSession(configuration) {
  const client = new AnalyticsWorkerClient();
  const cacheName = "regulations-analytics-integration";
  const fixture = await (await fetch("/fixture.json")).json();
  const comment = {id: "UNICODE", text: "🐟 Cafe\u0301 buffers protect habitat."};
  const dataset = {...fixture.dataset, comments: [...fixture.dataset.comments, comment]};
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(comment.text));
  const variant = "v-" + Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
  const rows = [
    ...fixture.passage_rows,
    {passage: {variant_id: variant, start: 2, end: 15}, vector: [0, 0, 0, 1]},
  ];
  const matrix = Float32Array.from(rows.flatMap(row => row.vector));
  const input = {
    dataset,
    settings: fixture.settings,
    embeddings: {model: fixture.model, passages: rows.map(row => row.passage)},
  };
  const request = (action, message, progress) => client.submit(action, message, progress).promise;
  const staged = [];
  try {
    await request("init", configuration);
    const buffer = matrix.slice().buffer;
    const loaded = await request("load", {payload: input, buffer}, stage => staged.push(stage));
    check(buffer.byteLength === 0, "The input matrix must be transferred");
    check(loaded.collection.collected_count === dataset.comments.length, "Wrong record count");
    check(loaded.collection.status === dataset.status, "Collection status lost");
    check(loaded.collection.reported_count === dataset.reported_count, "Reported count lost");
    check(staged.includes("duplicates") && staged.includes("index"), "Missing load progress");

    const filters = {record_ids: [comment.id]};
    const old = request("query", {payload: {mode: "keyword", text: "wetland"}});
    const oldOutcome = old.catch(error => error.name);
    const keyword = await request("query", {
      payload: {mode: "keyword", text: "café", selection: filters},
    });
    check(await oldOutcome === "AbortError", "Superseded search resolved");
    const lexical = keyword.hits[0]?.evidence;
    check(lexical?.match_start === 2 && lexical.match_end === 7, "Invalid Unicode FTS offsets");

    const vector = Float32Array.of(0, 0, 0, 1).buffer;
    const semantic = await request("query", {
      payload: {mode: "semantic", selection: filters}, buffer: vector,
    });
    const passage = semantic.hits[0]?.evidence;
    check(vector.byteLength === 0 && passage?.passage_id, "Semantic vector ownership or hit lost");
    check(passage.text === [...comment.text].slice(2, 15).join(""), "Invalid passage offsets");

    const timeline = await request("timeline", {payload: {stack_by: "document", top: 2}});
    check(timeline.totals.submissions === dataset.comments.length, "Timeline lost records");

    const replacement = {...input, dataset: {
      ...dataset, comments: [...dataset.comments, ...Array.from({length: 150}, (_, index) => ({
        id: "CANCELLED-" + index, text: "Public comment about transit route " + index,
      }))],
    }};
    let cancelledAt;
    const cancelled = client.submit("load", {payload: replacement, buffer: matrix.slice().buffer}, stage => {
      if (stage === "duplicate_signatures") {
        cancelledAt = performance.now();
        cancelled.cancel();
      }
    });
    check(await cancelled.promise.catch(error => error.name) === "AbortError", "Load not cancelled");
    // A timeline after the cancelled replacement still sees the original indexes.
    await request("query", {payload: {mode: "keyword", text: "café", selection: filters}});
    const cancelAndQueryMs = performance.now() - cancelledAt;
    const retained = await request("timeline", {});
    check(retained.totals.submissions === dataset.comments.length, "Cancelled load lost active state");

    const stale = {...input, dataset: {...dataset, provenance: "edited"}, cache_key: loaded.cache_key};
    const rejected = await request("load", {payload: stale, buffer: matrix.slice().buffer})
      .catch(error => error.message);
    check(rejected.includes("Cached embeddings"), "A stale matrix cache was accepted");

    const diskStarted = performance.now();
    await saveEmbeddings(cacheName, loaded.cache_key, input.embeddings, matrix.buffer);
    const savedAt = performance.now();
    const cached = await restoreEmbeddings(cacheName);
    const restoredAt = performance.now();
    const reloaded = await request("load", {
      payload: {...input, embeddings: cached.specification, cache_key: cached.cacheKey},
      buffer: cached.buffer,
    });
    const rehydratedAt = performance.now();
    check(reloaded.analysis_fingerprint === loaded.analysis_fingerprint, "Unstable fingerprint");

    const oversized = {...input, embeddings: {...input.embeddings, model: {...fixture.model, dimensions: 1}}};
    const error = await request("load", {payload: oversized, buffer: matrix.slice().buffer})
      .catch(failure => failure.message);
    check(error.includes("row-aligned"), "Invalid matrix accepted");
    const dimensions = 65536;
    const overBudget = {...input, embeddings: {
      model: {...fixture.model, dimensions}, passages: input.embeddings.passages,
    }};
    const budgetError = await request("load", {
      payload: overBudget, buffer: new ArrayBuffer(rows.length * dimensions * 4),
    }).catch(failure => failure.message);
    check(budgetError.includes("memory budget"), "Worker budget was not enforced");

    if (configuration.inference) {
      const first = await request("infer", {text: comment.text});
      const repeat = await request("infer", {text: comment.text});
      check(first.vector instanceof ArrayBuffer && first.vector.byteLength === 1536, "Inference transfer failed");
      const repeated = new Uint8Array(repeat.vector);
      check(new Uint8Array(first.vector).every((byte, i) => byte === repeated[i]), "Reused model result changed");
    }
    await request("reset", {});
    const reset = await request("query", {payload: {text: "wetland"}}).catch(failure => failure.message);
    check(reset.includes("Load a dataset"), "Reset failed");
    return {
      stages: staged, cache: "validated", cancellation: "validated", transfer: "validated",
      unicode_offsets: "validated", model: configuration.inference ? "reused" : "skipped",
      cache_write_ms: savedAt - diskStarted, cache_read_ms: restoredAt - savedAt,
      cache_rehydrate_ms: rehydratedAt - restoredAt,
      cancel_and_query_ms: cancelAndQueryMs,
    };
  } finally {
    client.close();
    await clearEmbeddings(cacheName);
  }
}
