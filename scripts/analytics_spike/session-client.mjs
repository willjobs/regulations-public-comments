// One latest search per client. Discard old results even if they are already in transit.
export class AnalyticsWorkerClient {
  #worker;
  #nextId = 0;
  #pending = new Map();
  #latestQuery;
  #closed = false;

  constructor(url = new URL("./session-worker.mjs", import.meta.url)) {
    this.#worker = new Worker(url, {type: "module"});
    this.#worker.addEventListener("message", ({data}) => {
      const request = this.#pending.get(data.id);
      if (!request) return;
      if (data.phase === "progress") {
        request.progress?.(data.stage);
      } else {
        this.#pending.delete(data.id);
        if (data.id === this.#latestQuery) this.#latestQuery = undefined;
        if (data.phase === "result") request.resolve(data.result);
        else if (data.phase === "cancelled") request.reject(new DOMException("Job cancelled", "AbortError"));
        else request.reject(new Error(data.message));
      }
    });
    this.#worker.addEventListener("error", event => this.close(event.message || "Worker failed"));
    this.#worker.addEventListener("messageerror", () => this.close("Worker message could not be read"));
  }

  submit(action, message = {}, progress) {
    if (this.#closed) throw new Error("Worker client is closed");
    const id = ++this.#nextId;
    if (action === "query") {
      if (this.#latestQuery !== undefined) this.cancel(this.#latestQuery);
      this.#latestQuery = id;
    }
    const promise = new Promise((resolve, reject) => {
      this.#pending.set(id, {resolve, reject, progress});
      try {
        const transfer = message.buffer instanceof ArrayBuffer ? [message.buffer] : [];
        this.#worker.postMessage({...message, id, action}, transfer);
      } catch (error) {
        this.#pending.delete(id);
        if (id === this.#latestQuery) this.#latestQuery = undefined;
        reject(error);
      }
    });
    return {promise, cancel: () => this.cancel(id)};
  }

  cancel(id) {
    const request = this.#pending.get(id);
    if (!request) return;
    this.#pending.delete(id);
    if (this.#latestQuery === id) this.#latestQuery = undefined;
    request.reject(new DOMException("Job cancelled", "AbortError"));
    this.#worker.postMessage({id, action: "cancel"});
  }

  close(reason = "Worker client closed") {
    this.#closed = true;
    this.#worker.terminate();
    for (const {reject} of this.#pending.values()) reject(new DOMException(reason, "AbortError"));
    this.#pending.clear();
    this.#latestQuery = undefined;
  }
}
