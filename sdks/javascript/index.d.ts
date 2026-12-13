export type Artifact = {
  bytes: Buffer;
  filename: string;
  mediaType: string;
  headers: Record<string, string>;
};

export class AuroraAPIError extends Error {
  status: number;
  requestId: string | null;
  constructor(status: number, message: string, requestId?: string | null);
}

export class AuroraClient {
  constructor(options: { baseUrl: string; apiKey?: string; timeoutMs?: number });
  request(path: string, options?: { method?: string; body?: unknown; binary?: boolean }): Promise<any>;
  capabilities(): Promise<any>;
  engines(): Promise<any>;
  providers(): Promise<any>;
  usage(): Promise<any>;
  create(payload: Record<string, unknown>): Promise<Artifact>;
  smartCreate(engineType: string, prompt: string, options?: Record<string, unknown>): Promise<Artifact>;
  submitJob(payload: Record<string, unknown>): Promise<any>;
  getJob(jobId: string): Promise<any>;
  cancelJob(jobId: string): Promise<any>;
  downloadJob(jobId: string): Promise<Artifact>;
  translate(text: string, targetLanguage: string, sourceLanguage?: string): Promise<any>;
  translateDocument(text: string, targetLanguage: string, sourceLanguage?: string, options?: Record<string, unknown>): Promise<Artifact>;
  translateBatch(texts: string[], targetLanguage: string, sourceLanguage?: string): Promise<any>;
  translateFile(file: Blob, targetLanguage: string, options?: { sourceLanguage?: string; outputFormat?: "docx" | "pdf"; includeOriginal?: boolean }): Promise<Artifact>;
  educationLesson(topic: string, level?: "beginner" | "intermediate" | "advanced", options?: Record<string, unknown>): Promise<any>;
  educationQuiz(topic: string, options?: Record<string, unknown>): Promise<any>;
  supportAnswer(question: string, knowledge: Array<Record<string, unknown>>, maxSources?: number): Promise<any>;
  analyzeBusinessMetrics(metrics: Array<Record<string, unknown>>): Promise<any>;
  planAgentTask(goal: string, actions: string[]): Promise<any>;
  researchPack(query: string, options?: Record<string, unknown>): Promise<Artifact>;
  detectLanguage(text: string): Promise<any>;
  translationLanguages(): Promise<any>;
  synthesizeSpeech(text: string, voice?: string, rate?: string): Promise<Artifact>;
  research(query: string, maxResults?: number): Promise<any>;
}
