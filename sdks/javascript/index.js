/** Minimal Node.js 18+ client for AURORA Creation Engine. */
export class AuroraAPIError extends Error {
  constructor(status, message, requestId = null) {
    super(message);
    this.name = "AuroraAPIError";
    this.status = status;
    this.requestId = requestId;
  }
}

export class AuroraClient {
  constructor({ baseUrl, apiKey, timeoutMs = 120000 }) {
    if (!baseUrl) throw new TypeError("baseUrl is required");
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.apiKey = apiKey;
    this.timeoutMs = timeoutMs;
  }

  async request(path, { method = "GET", body, binary = false } = {}) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      const headers = {};
      if (this.apiKey) headers["X-API-Key"] = this.apiKey;
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await fetch(this.baseUrl + path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
      if (!response.ok) {
        let message = response.statusText || "AURORA request failed";
        try {
          const payload = await response.json();
          message = payload.detail || payload.message || message;
        } catch { /* retain the HTTP status message */ }
        throw new AuroraAPIError(response.status, message, response.headers.get("X-Request-ID"));
      }
      if (binary) {
        return {
          bytes: Buffer.from(await response.arrayBuffer()),
          filename: this.filename(response.headers.get("Content-Disposition")) || "aurora-artifact",
          mediaType: response.headers.get("Content-Type") || "application/octet-stream",
          headers: Object.fromEntries([...response.headers].filter(([key]) => key.startsWith("x-aurora-") || key === "x-request-id")),
        };
      }
      return response.json();
    } finally {
      clearTimeout(timeout);
    }
  }

  filename(disposition) {
    if (!disposition) return null;
    const match = disposition.match(/filename\*?=(?:UTF-8''|")?([^";]+)/i);
    return match ? decodeURIComponent(match[1].replace(/"$/, "")) : null;
  }

  capabilities() { return this.request("/api/v1/capabilities"); }
  engines() { return this.request("/api/v1/engines"); }
  providers() { return this.request("/api/v1/providers"); }
  usage() { return this.request("/api/v1/usage"); }
  create(payload) { return this.request("/api/v1/create", { method: "POST", body: payload, binary: true }); }
  smartCreate(engineType, prompt, options = {}) {
    return this.request("/api/v1/smart-create", { method: "POST", body: { engine_type: engineType, prompt, ...options }, binary: true });
  }
  submitJob(payload) { return this.request("/api/v1/jobs", { method: "POST", body: payload }); }
  getJob(jobId) { return this.request("/api/v1/jobs/" + encodeURIComponent(jobId)); }
  cancelJob(jobId) { return this.request("/api/v1/jobs/" + encodeURIComponent(jobId), { method: "DELETE" }); }
  downloadJob(jobId) {
    return this.request("/api/v1/jobs/" + encodeURIComponent(jobId) + "/download", { binary: true });
  }
  translate(text, targetLanguage, sourceLanguage = "auto") {
    return this.request("/api/v1/translate", { method: "POST", body: {
      text, target_language: targetLanguage, source_language: sourceLanguage
    }});
  }
  translateDocument(text, targetLanguage, sourceLanguage = "auto", options = {}) {
    return this.request("/api/v1/translate/document", { method: "POST", body: {
      text, target_language: targetLanguage, source_language: sourceLanguage, ...options
    }, binary: true });
  }
  async translateFile(file, targetLanguage, { sourceLanguage = "auto", outputFormat = "docx", includeOriginal = false } = {}) {
    const form = new FormData();
    form.append("file", file);
    form.append("target_language", targetLanguage);
    form.append("source_language", sourceLanguage);
    form.append("output_format", outputFormat);
    form.append("include_original", String(includeOriginal));
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      const headers = this.apiKey ? { "X-API-Key": this.apiKey } : {};
      const response = await fetch(this.baseUrl + "/api/v1/translate/file", { method: "POST", headers, body: form, signal: controller.signal });
      if (!response.ok) {
        let message = response.statusText || "AURORA request failed";
        try { const payload = await response.json(); message = payload.detail || payload.message || message; } catch {}
        throw new AuroraAPIError(response.status, message, response.headers.get("X-Request-ID"));
      }
      return { bytes: Buffer.from(await response.arrayBuffer()), filename: this.filename(response.headers.get("Content-Disposition")) || "translated-document", mediaType: response.headers.get("Content-Type") || "application/octet-stream", headers: Object.fromEntries([...response.headers].filter(([key]) => key.startsWith("x-aurora-") || key === "x-request-id")) };
    } finally { clearTimeout(timeout); }
  }
  translateBatch(texts, targetLanguage, sourceLanguage = "auto") {
    return this.request("/api/v1/translate/batch", { method: "POST", body: {
      texts, target_language: targetLanguage, source_language: sourceLanguage
    }});
  }
  detectLanguage(text) {
    return this.request("/api/v1/translate/detect", { method: "POST", body: { text } });
  }
  translationLanguages() { return this.request("/api/v1/translate/languages"); }
  educationLesson(topic, level = "beginner", options = {}) {
    return this.request("/api/v1/education/lesson", { method: "POST", body: { topic, level, ...options } });
  }
  educationQuiz(topic, options = {}) {
    return this.request("/api/v1/education/quiz", { method: "POST", body: { topic, ...options } });
  }
  supportAnswer(question, knowledge, maxSources = 3) {
    return this.request("/api/v1/support/answer", { method: "POST", body: { question, knowledge, max_sources: maxSources } });
  }
  analyzeBusinessMetrics(metrics) {
    return this.request("/api/v1/business/metrics", { method: "POST", body: { metrics } });
  }
  planAgentTask(goal, actions) {
    return this.request("/api/v1/agents/plan", { method: "POST", body: { goal, actions } });
  }
  researchPack(query, options = {}) {
    return this.request("/api/v1/research/pack", { method: "POST", body: { query, ...options }, binary: true });
  }
  synthesizeSpeech(text, voice = "en-US-AriaNeural", rate = "+0%") {
    return this.request("/api/v1/audio/speech", { method: "POST", body: { text, voice, rate }, binary: true });
  }
  research(query, maxResults = 10) {
    return this.request("/api/v1/research/search", { method: "POST", body: { query, max_results: maxResults } });
  }
}
