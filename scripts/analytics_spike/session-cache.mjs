// Keep one saved embedding buffer per cache name. The worker verifies its key on load.
function openCache(name) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(name, 1);
    request.onupgradeneeded = () => request.result.createObjectStore("embeddings");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function accessCache(name, mode, operation) {
  const database = await openCache(name);
  try {
    return await new Promise((resolve, reject) => {
      const transaction = database.transaction("embeddings", mode);
      const request = operation(transaction.objectStore("embeddings"));
      transaction.oncomplete = () => resolve(request.result);
      transaction.onabort = () => reject(transaction.error);
    });
  } finally {
    database.close();
  }
}

export async function saveEmbeddings(name, cacheKey, specification, buffer) {
  if (typeof cacheKey !== "string" || !cacheKey.startsWith("embedding-buffer-1:") ||
      !(buffer instanceof ArrayBuffer)) {
    throw new Error("Expected a validated cache key and an embedding buffer");
  }
  await accessCache(name, "readwrite", store => store.put({
    schema: 1, cacheKey, specification, buffer,
  }, "latest"));
}

export async function restoreEmbeddings(name) {
  const saved = await accessCache(name, "readonly", store => store.get("latest"));
  if (saved?.schema !== 1 || !(saved.buffer instanceof ArrayBuffer)) return undefined;
  return saved;
}

export async function clearEmbeddings(name) {
  await accessCache(name, "readwrite", store => store.delete("latest"));
}
