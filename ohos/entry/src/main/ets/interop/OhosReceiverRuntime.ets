import qfliRunner, {
  BackendLease, RunnerHandle, InteropRunnerOptions, InteropNativeRequest,
  InteropNativeOutcome, InteropNativeStopOutcome,
} from 'libqfli_ohos_runner.so';
import {
  ReceiverAction, ReceiverArtifact, ReceiverArtifactAbi, ReceiverArtifactDescriptor,
  ReceiverArtifactRunMode, ReceiverClock, ReceiverExecutionContext, ReceiverInputFallback,
  ReceiverInputOverlay, ReceiverPreparationControl, ReceiverRequest, ReceiverRequestError,
  ReceiverRuntimeHandle, ReceiverRuntimeOutcome, ReceiverRuntimeReason, ReceiverStopOutcome,
  ReceiverStopReason, StdinPolicy, boundReceiverText, sameBinding, validateProjectRoot,
  validateRelativePath,
} from './shared/core/index';

/** Only the private native bridge is injectable; Core remains the session authority. */
export interface OhosReceiverNativePort {
  reserveBackend: (cacheDirectory: string) => BackendLease | null;
  releaseBackend: (lease: BackendLease) => boolean;
  createInterop: (options: InteropRunnerOptions) => RunnerHandle | null;
  startInterop: (handle: RunnerHandle, request: InteropNativeRequest) => Promise<InteropNativeOutcome>;
  stopAndRelease: (handle: RunnerHandle) => Promise<InteropNativeStopOutcome>;
}

export interface OhosReceiverRuntimePorts {
  /** The same application context.cacheDir used by the editor, not the project stage. */
  readonly cacheDirectory: string;
  readonly clock: ReceiverClock;
  readonly sha256: (bytes: Uint8Array) => string;
  /** Settle only after actual preparation I/O quiesces, also on stop/failure. */
  readonly prepareToolchain: (control: ReceiverPreparationControl) => Promise<string>;
  /** Uncancelled, operation-owned temporary-resource cleanup. False retains the lease. */
  readonly releasePreparation: (control: ReceiverPreparationControl) => Promise<boolean>;
  readonly native?: OhosReceiverNativePort;
}

export interface OhosReceiverRuntime {
  readonly startRuntime: (request: ReceiverRequest, context: ReceiverExecutionContext) => ReceiverRuntimeHandle;
}

function validateRequest(request: ReceiverRequest, context: ReceiverExecutionContext): void {
  if ((request.action !== ReceiverAction.compile && request.action !== ReceiverAction.run) ||
      (request.language !== 'c' && request.language !== 'cpp') || request.purpose !== 'execute' ||
      request.options.size !== 0 || !sameBinding(request, context.binding) ||
      context.binding.receiver.bundle !== request.expectedReceiverBundle ||
      !validateProjectRoot(context.projectRoot) || !validateRelativePath(request.entry) ||
      !/\.(c|cc|cpp|cxx)$/.test(request.entry) || !request.files.some(file => file.path === request.entry) ||
      !Number.isSafeInteger(context.deadlineMs) || context.deadlineMs < 0 ||
      context.input.eof !== true || context.input.stdinPresent !== request.stdinPresent ||
      context.input.bytes.length !== request.stdinBytes.length || context.input.bytes.length > 4096 ||
      (!request.stdinPresent && context.input.bytes.length !== 0)) {
    throw new ReceiverRequestError('bad_request');
  }
  for (let index = 0; index < context.input.bytes.length; index++) {
    if (context.input.bytes[index] !== request.stdinBytes[index]) throw new ReceiverRequestError('bad_request');
  }
  if (request.action === ReceiverAction.compile) {
    if (context.input.policy !== StdinPolicy.none || request.stdinPresent || context.input.bytes.length !== 0 ||
        context.input.fallback !== ReceiverInputFallback.eof || context.input.overlay !== ReceiverInputOverlay.none) {
      throw new ReceiverRequestError('bad_request');
    }
  } else if (context.input.policy !== StdinPolicy.requestPreferredProjectInputFileFallback ||
      context.input.fallback !== (request.stdinPresent ? ReceiverInputFallback.eof : ReceiverInputFallback.stagedProjectInputFile) ||
      context.input.overlay !== (request.stdinPresent ? ReceiverInputOverlay.explicitStdin : ReceiverInputOverlay.none)) {
    throw new ReceiverRequestError('bad_request');
  }
}

class RuntimeOperation implements ReceiverRuntimeHandle {
  readonly completion: Promise<ReceiverRuntimeOutcome>;
  private readonly ports: OhosReceiverRuntimePorts;
  private readonly native: OhosReceiverNativePort;
  private readonly request: ReceiverRequest;
  private readonly context: ReceiverExecutionContext;
  private readonly input: Uint8Array;
  private readonly argv: string[];
  private readonly control: ReceiverPreparationControl;
  private readonly listeners = new Set<(reason: ReceiverStopReason) => void>();
  private lease: BackendLease | null = null;
  private handle: RunnerHandle | null = null;
  private admissionFailed = false;
  private stopReason: ReceiverStopReason | null = null;
  private cancelTimer: (() => void) | null = null;
  private preparing = false;
  private preparationReleased = false;
  private cleanup: Promise<ReceiverStopOutcome> | null = null;
  private nativeStop: Promise<InteropNativeStopOutcome> | null = null;
  private released = false;

  constructor(ports: OhosReceiverRuntimePorts, request: ReceiverRequest, context: ReceiverExecutionContext) {
    this.ports = ports;
    this.native = ports.native ?? qfliRunner;
    this.request = request;
    this.context = context;
    this.input = new Uint8Array(context.input.bytes);
    this.argv = request.argv.slice();
    this.control = {
      deadlineMs: context.deadlineMs,
      stopReason: (): ReceiverStopReason | null => this.currentStop(),
      onStop: (listener: (reason: ReceiverStopReason) => void): (() => void) => {
        const reason = this.currentStop();
        if (reason !== null) {
          try { listener(reason); } catch { /* A listener cannot bypass cleanup. */ }
        } else {
          this.listeners.add(listener);
        }
        return (): void => { this.listeners.delete(listener); };
      },
    };
    // Reserve before any resource preparation, including across Ability runtimes.
    try {
      this.lease = this.native.reserveBackend(ports.cacheDirectory);
      this.admissionFailed = this.lease === null;
    } catch {
      this.admissionFailed = true;
    }
    // No prepare/native launch/publication can re-enter Core before this handle returns.
    this.completion = Promise.resolve().then(() => this.execute());
  }

  private now(): number {
    const value = this.ports.clock.now();
    if (!Number.isSafeInteger(value) || value < 0) throw new Error('clock_unavailable');
    return value;
  }

  private latch(reason: ReceiverStopReason): void {
    if (this.stopReason !== null) return;
    this.stopReason = reason;
    for (const listener of this.listeners) {
      try { listener(reason); } catch { /* Notify every operation-owned listener. */ }
    }
    this.listeners.clear();
  }

  private currentStop(): ReceiverStopReason | null {
    if (this.stopReason === null && this.now() >= this.context.deadlineMs) this.latch(ReceiverStopReason.timeout);
    return this.stopReason;
  }

  private stoppedOutcome(): ReceiverRuntimeOutcome {
    return {
      exitCode: this.stopReason === ReceiverStopReason.timeout ? 124 : 130,
      reason: ReceiverRuntimeReason.programExit, text: '', outputTruncated: false,
    };
  }

  private failure(text: string): ReceiverRuntimeOutcome {
    const bounded = boundReceiverText(text);
    return { exitCode: 1, reason: ReceiverRuntimeReason.receiverError, text: bounded.text, outputTruncated: bounded.truncated };
  }

  private async releasePreparedResources(): Promise<boolean> {
    if (!this.preparing || this.preparationReleased) return true;
    try {
      this.preparationReleased = await this.ports.releasePreparation(this.control) === true;
    } catch {
      this.preparationReleased = false;
    }
    return this.preparationReleased;
  }

  private async execute(): Promise<ReceiverRuntimeOutcome> {
    try {
      if (this.admissionFailed) return this.failure('runner_busy');
      if (this.currentStop() !== null) return this.stoppedOutcome();
      this.cancelTimer = this.ports.clock.schedule(Math.max(0, this.context.deadlineMs - this.now()), () => {
        this.stopAndRelease(ReceiverStopReason.timeout).catch(() => { /* Keep unconfirmed ownership. */ });
      });
      this.preparing = true;
      const root = await this.ports.prepareToolchain(this.control);
      if (this.currentStop() !== null) return this.stoppedOutcome();
      // A successful native worker may release its lease itself. No preparation
      // temporary resource may still be owned when that worker is launched.
      if (!await this.releasePreparedResources()) return this.failure('toolchain_cleanup_failed');
      if (this.currentStop() !== null) return this.stoppedOutcome();
      const handle = this.native.createInterop({ toolchainRoot: root, backendLease: this.lease as BackendLease });
      if (handle === null || handle === undefined) return this.failure('native_initialization_failed');
      this.handle = handle;
      if (this.currentStop() !== null) return this.stoppedOutcome();
      const remaining = Math.floor(this.context.deadlineMs - this.now());
      if (remaining <= 0) {
        this.latch(ReceiverStopReason.timeout);
        return this.stoppedOutcome();
      }
      const nativeRequest: InteropNativeRequest = {
        action: this.request.action === ReceiverAction.compile ? 'compile' : 'run',
        projectPath: this.context.projectRoot,
        entryFile: `${this.context.projectRoot}/${this.request.entry}`,
        cacheDirectory: this.ports.cacheDirectory,
        stdinPresent: this.context.input.stdinPresent,
        stdin: this.input,
        argv: this.argv,
        timeoutMs: Math.min(120000, remaining),
      };
      // startInterop may throw synchronously before it returns a Promise.
      const result = await this.native.startInterop(handle, nativeRequest);
      if (this.currentStop() !== null) return this.stoppedOutcome();
      if (!Number.isInteger(result.exitCode) || result.exitCode < 0 || result.exitCode > 255) {
        return this.failure('invalid_native_outcome');
      }
      const bounded = boundReceiverText(result.text);
      if (this.request.action === ReceiverAction.compile && result.exitCode === 0) {
        const artifact = this.compileArtifact(result.artifact);
        if (this.currentStop() !== null) return this.stoppedOutcome();
        // Independent native bytes, never a scratch path. Core copies them into
        // grant-owned storage. Publication and its failure are part of completion.
        await this.context.publishArtifacts([artifact]);
        if (this.currentStop() !== null) return this.stoppedOutcome();
      }
      return {
        exitCode: result.exitCode,
        reason: result.exitCode === 0 ? ReceiverRuntimeReason.completed : ReceiverRuntimeReason.programExit,
        text: bounded.text, outputTruncated: result.outputTruncated || bounded.truncated,
      };
    } catch {
      if (this.stopReason !== null) return this.stoppedOutcome();
      return this.failure('native_runtime_failed');
    }
  }

  private compileArtifact(bytes: Uint8Array): ReceiverArtifact {
    const magic: number[] = [0, 97, 115, 109, 1, 0, 0, 0];
    if (bytes.length <= magic.length || bytes.length > 33554432) throw new Error('invalid_wasi_artifact');
    for (let index = 0; index < magic.length; index++) {
      if (bytes[index] !== magic[index]) throw new Error('invalid_wasi_artifact');
    }
    const digest = this.ports.sha256(bytes);
    if (!/^[0-9a-f]{64}$/.test(digest)) throw new Error('invalid_artifact_digest');
    const descriptor: ReceiverArtifactDescriptor = {
      id: 'program', path: 'program.wasm', type: 'wasm-wasi', size: bytes.length,
      sha256: digest, abi: ReceiverArtifactAbi.none, runMode: ReceiverArtifactRunMode.vm,
    };
    return { path: descriptor.path, bytes, descriptor };
  }

  private stopNative(): Promise<InteropNativeStopOutcome> {
    if (this.nativeStop === null) {
      try {
        this.nativeStop = this.native.stopAndRelease(this.handle as RunnerHandle).then(
          (outcome: InteropNativeStopOutcome): InteropNativeStopOutcome => outcome,
          (): InteropNativeStopOutcome => ({ runtimeStopped: false, resourcesReleased: false }),
        );
      } catch {
        const outcome: InteropNativeStopOutcome = { runtimeStopped: false, resourcesReleased: false };
        this.nativeStop = Promise.resolve(outcome);
      }
    }
    return this.nativeStop;
  }

  stopAndRelease(reason: ReceiverStopReason): Promise<ReceiverStopOutcome> {
    this.latch(reason);
    if (this.cancelTimer !== null) { this.cancelTimer(); this.cancelTimer = null; }
    if (this.cleanup !== null) return this.cleanup;
    // Request native cancellation now, not after awaiting compilation/publication.
    const pendingNative = this.handle === null ? null : this.stopNative();
    this.cleanup = Promise.resolve().then(async (): Promise<ReceiverStopOutcome> => {
      // Never abandon preparation, native work, or a publication Promise with a race.
      await this.completion;
      let runtimeStopped = this.handle === null;
      let nativeReleased = this.handle === null;
      if (this.handle !== null) {
        try {
          const outcome = await (pendingNative ?? this.stopNative());
          runtimeStopped = outcome.runtimeStopped === true;
          nativeReleased = outcome.resourcesReleased === true;
        } catch { runtimeStopped = false; nativeReleased = false; }
      }
      let preparationReleased = false;
      if (runtimeStopped && nativeReleased) preparationReleased = await this.releasePreparedResources();
      if (runtimeStopped && nativeReleased && preparationReleased && !this.released) {
        if (this.handle !== null || this.lease === null) {
          this.released = true;
        } else {
          try { this.released = this.native.releaseBackend(this.lease) === true; } catch { this.released = false; }
        }
      }
      const result: ReceiverStopOutcome = {
        runtimeStopped, resourcesReleased: nativeReleased && preparationReleased && this.released,
      };
      if (!result.runtimeStopped || !result.resourcesReleased) {
        this.nativeStop = null;
        this.cleanup = null;
      }
      return result;
    });
    return this.cleanup;
  }
}

class OhosReceiverRuntimeImpl implements OhosReceiverRuntime {
  private readonly ports: OhosReceiverRuntimePorts;
  constructor(ports: OhosReceiverRuntimePorts) { this.ports = ports; }
  startRuntime(request: ReceiverRequest, context: ReceiverExecutionContext): ReceiverRuntimeHandle {
    validateRequest(request, context);
    return new RuntimeOperation(this.ports, request, context);
  }
}

/** Platform/Ability wiring supplies real preparation, monotonic clock and grant ports. */
export function createOhosReceiverRuntime(ports: OhosReceiverRuntimePorts): OhosReceiverRuntime {
  return new OhosReceiverRuntimeImpl(ports);
}
