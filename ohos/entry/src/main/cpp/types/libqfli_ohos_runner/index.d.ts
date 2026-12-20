/** The opaque napi_external returned by create. */
export type RunnerHandle = object;

/** Opaque single-use reservation of the canonical application cache directory. */
export type BackendLease = object;

export interface RunnerEvent {
  kind: 'stdout' | 'stderr' | 'exit';
  text?: string;
  exitCode?: number;
}

export interface RunnerOptions {
  toolchainRoot: string;
  /** Reserve before preparation; successful create binds this single-use lease to one handle. */
  backendLease?: BackendLease;
  /** Legacy native-executable options are ignored by the WASI interpreter backend. */
  executorPath?: string;
  compilerPath?: string;
  linkerPath?: string;
  runtimeDirectory?: string;
  onEvent: (event: RunnerEvent) => void;
}

export interface AnalysisDocument {
  path: string;
  text: string;
}

export interface InteropRunnerOptions {
  toolchainRoot: string;
  backendLease: BackendLease;
}

/** Private native mapping of an already authenticated Core source request. */
export interface InteropNativeRequest {
  action: 'compile' | 'run';
  projectPath: string;
  /** One absolute canonical source path; no source-list/CLI options channel. */
  entryFile: string;
  /** The same application context.cacheDir that reserveBackend opened. */
  cacheDirectory: string;
  stdinPresent: boolean;
  stdin: Uint8Array;
  /** Program arguments excluding argv[0]. */
  argv: string[];
  /** Positive remaining milliseconds in the original Core deadline, at most 120000. */
  timeoutMs: number;
}

export interface InteropNativeOutcome {
  exitCode: number;
  /** Combined stdout/stderr prefix, at most 4096 UTF-8 bytes. */
  text: string;
  outputTruncated: boolean;
  /** Independent complete WASI bytes only for a successful compile; otherwise empty. */
  artifact: Uint8Array;
}

export interface InteropNativeStopOutcome {
  runtimeStopped: boolean;
  resourcesReleased: boolean;
}

interface QfliOhosRunner {
  /** Null means busy/unavailable. The opened directory dev/inode binds this lease. */
  reserveBackend(cacheDirectory: string): BackendLease | null;
  /** Repeated release returns true; launched resources cannot bypass verified teardown. */
  releaseBackend(lease: BackendLease): boolean;
  /** No native work starts here. Invalid/consumed supplied leases never auto-acquire. */
  createInterop(options: InteropRunnerOptions): RunnerHandle | null;
  /** Owns stop/deadline before asynchronous native launch; emits no editor events. */
  startInterop(handle: RunnerHandle, request: InteropNativeRequest): Promise<InteropNativeOutcome>;
  /** Interop handles only. Awaits real teardown; failed cleanup retains ownership for retry. */
  stopAndRelease(handle: RunnerHandle): Promise<InteropNativeStopOutcome>;
  create(options: RunnerOptions): RunnerHandle | null;
  run(handle: RunnerHandle, projectPath: string, entryFile: string,
    sources: string[], temporaryDirectory: string): boolean;
  /** Syntax/type-check exact unsaved buffers; emits structured UTF-8 byte ranges. */
  analyze(handle: RunnerHandle, projectPath: string, activeFile: string,
    isCpp: boolean, documents: AnalysisDocument[], cacheDirectory: string): boolean;
  /**
   * Runs one explicit terminal command (clang/clang++ or ./program) through the
   * same signed compiler/interpreter session as run, but with an argv instead
   * of project source discovery. Returns false when the command is rejected.
   */
  terminal(handle: RunnerHandle, projectRoot: string, workingDirectory: string,
    command: string, arguments: string[], cacheDirectory: string): boolean;
  cancel(handle: RunnerHandle): void;
  destroy(handle: RunnerHandle): void;
}

declare const qfliRunner: QfliOhosRunner;
export default qfliRunner;
