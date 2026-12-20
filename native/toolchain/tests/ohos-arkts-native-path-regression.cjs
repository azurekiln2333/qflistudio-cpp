/* Exercise the actual ArkTS WASI-resource preparation and start path.
 * Usage: node ohos-arkts-native-path-regression.cjs <typescript.js>
 * The historical filename is retained for existing validation commands.
 */
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
if (!process.argv[2]) throw new Error('Pass the OHOS build tools typescript.js path.');
const ts = require(path.resolve(process.argv[2]));
const repo = path.resolve(__dirname, '../../..');
const file = path.join(repo, 'ohos/entry/src/main/ets/plugins/QfliCNative.ets');
const source = fs.readFileSync(file, 'utf8');
const compiled = ts.transpileModule(source + '\nexport { start, analyzeStart, terminalStart, cancel };', {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  reportDiagnostics: true,
});
assert.equal(compiled.diagnostics.filter(d => d.category === ts.DiagnosticCategory.Error).length, 0);
const resources = [
  'share/wasi-sysroot/include/wasm32-wasip1/stdio.h',
  'share/wasi-sysroot/include/wasm32-wasip1/eh/c++/v1/vector',
  'share/wasi-sysroot/include/wasm32-wasip1/eh/c++/v1/stdexcept',
  'share/wasi-sysroot/lib/wasm32-wasip1/crt1-command.o',
  'share/wasi-sysroot/lib/wasm32-wasip1/libc.a',
  'share/wasi-sysroot/lib/wasm32-wasip1/eh/libc++.a',
  'share/wasi-sysroot/lib/wasm32-wasip1/eh/libc++abi.a',
  'share/wasi-sysroot/lib/wasm32-wasip1/eh/libunwind.a',
  'share/wasi-sysroot/lib/wasm32-wasip1/libsetjmp.a',
  'share/wasi-sysroot/lib/wasm32-wasip1/libwasi-emulated-process-clocks.a',
  'lib/clang/22/include/stddef.h',
  'lib/clang/22/lib/wasm32-unknown-wasip1/libclang_rt.builtins.a',
  'share/wasi-sysroot/include/wasm32-wasip1-threads/stdio.h',
  'share/wasi-sysroot/include/wasm32-wasip1-threads/pthread.h',
  'share/wasi-sysroot/include/wasm32-wasip1-threads/eh/c++/v1/vector',
  'share/wasi-sysroot/include/wasm32-wasip1-threads/eh/c++/v1/stdexcept',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/crt1-command.o',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/libc.a',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/libpthread.a',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/eh/libc++.a',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/eh/libc++abi.a',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/eh/libunwind.a',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/libsetjmp.a',
  'share/wasi-sysroot/lib/wasm32-wasip1-threads/libwasi-emulated-process-clocks.a',
  'lib/clang/22/lib/wasm32-unknown-wasip1-threads/libclang_rt.builtins.a',
];
const sha256 = data => crypto.createHash('sha256').update(data).digest('hex');
const root = '/files/forge-toolchain/ohos-wasi/1-1792074309446-wasi33-layout2';
const fixture = new Map(resources.map(name => [name, Buffer.from(`verified fixture ${name}`)]));
const manifest = {
  formatVersion: 2, llvmVersion: '22.1.0', llvmCommit: '4434dabb69916856b824f68a64b029c67175e532',
  wasiSdkVersion: '33.0', runtimeCommit: '845df599e7b71c98b0c77990c3aa3a10022bbaae',
  targetTriple: 'wasm32-unknown-wasip1', runtime: 'wasmedge-interpreter', execution: 'interpreter', jit: false,
  supportedTargets: ['wasm32-unknown-wasip1', 'wasm32-unknown-wasip1-threads'],
  threading: 'wasi-threads', maxWorkerThreads: 32,
  resources: resources.map(name => ({ path: name, size: fixture.get(name).length, sha256: sha256(fixture.get(name)) })),
};

async function scenario(options = {}) {
  const calls = [], replies = [], errors = [], logs = [], events = [];
  const files = new Map(), descriptors = new Map();
  const archive = Buffer.from('a signed resource ZIP fixture');
  const hapSlice = Buffer.concat([Buffer.alloc(17, 88), archive, Buffer.alloc(23, 99)]);
  let cursor = 0, nextFd = 101, extractionCount = 0, rawClosed = 0;
  function install() {
    for (const [name, bytes] of fixture) files.set(`${root}/${name}`, Buffer.from(bytes));
    files.set(`${root}/toolchain.json`, Buffer.from(JSON.stringify(manifest)));
  }
  if (options.cached !== false) {
    install();
    files.set(`${root}/.ready`, Buffer.from('ready\n'));
    if (options.staleManifest) {
      files.set(`${root}/toolchain.json`, Buffer.from(JSON.stringify({ ...manifest, ...options.staleManifest })));
    }
    if (options.corruptCache) files.get(`${root}/${resources[1]}`)[0] ^= 1;
  }
  const io = {
    OpenMode: { CREATE: 1, WRITE_ONLY: 2, TRUNC: 4 }, WhenceType: { SEEK_SET: 0 },
    accessSync: name => files.has(name),
    statSync: name => ({ isFile: () => files.has(name), size: files.get(name)?.length }),
    readTextSync: name => {
      if (!files.has(name)) throw new Error(`File not found: ${name}`);
      return files.get(name).toString('utf8');
    },
    rmdirSync(name) { for (const key of files.keys()) if (key.startsWith(name + '/')) files.delete(key); },
    mkdirSync() {},
    openSync(name) {
      files.set(name, Buffer.alloc(0));
      const fd = nextFd++;
      descriptors.set(fd, name);
      return { fd };
    },
    lseek(fd, offset) { assert.equal(fd, 99); cursor = offset; },
    async read(fd, buffer, { length }) {
      assert.equal(fd, 99);
      const count = Math.min(length, 7);
      new Uint8Array(buffer).set(hapSlice.subarray(cursor, cursor + count));
      cursor += count;
      return count;
    },
    async write(fd, buffer) {
      const bytes = Buffer.from(buffer), count = Math.min(bytes.length, 3), name = descriptors.get(fd);
      files.set(name, Buffer.concat([files.get(name), bytes.subarray(0, count)]));
      return count;
    },
    writeSync(fd, text) { files.set(descriptors.get(fd), Buffer.from(text)); },
    closeSync() {},
    unlinkSync(name) {
      if (options.archiveReleaseFailure) throw new Error('fixture archive unlink denied');
      files.delete(name);
    },
  };
  const backend = options.backend ?? nativeBackend();
  const native = {
    ...backend.api,
    create(configuration) {
      calls.push(['create', configuration]);
      assert.equal(configuration.toolchainRoot, root);
      assert(configuration.backendLease, 'Editor reserves before asynchronous preparation');
      for (const key of ['executorPath', 'compilerPath', 'linkerPath', 'runtimeDirectory']) {
        assert.equal(configuration[key], undefined, `Portable startup must not require ${key}`);
      }
      if (options.nativeFailure) throw new Error(options.nativeFailure);
      return backend.api.create(configuration);
    },
    run(...args) { calls.push(['run', ...args]); return backend.api.run(...args); },
    analyze(...args) { calls.push(['analyze', ...args]); return backend.api.analyze(...args); },
    terminal(...args) { calls.push(['terminal', ...args]); return backend.api.terminal(...args); },
    cancel(handle) { calls.push(['cancel']); backend.api.cancel(handle); },
    destroy(handle) { calls.push(['destroy']); backend.api.destroy(handle); },
  };
  class MethodChannel { setMethodCallHandler() {} }
  class EventChannel {
    setStreamHandler(handler) { handler.onListen({}, { success: event => events.push(event) }); }
  }
  const context = {
    filesDir: '/files', cacheDir: '/cache', bundleCodeDir: options.bundleCodeDir,
    applicationInfo: { nativeLibraryPath: options.libraryPath },
    resourceManager: {
      async getRawFd(name) {
        assert.equal(name, 'qfli_toolchain/ohos-wasi.zip');
        return { fd: 99, offset: 17, length: archive.length };
      },
      async closeRawFd() { rawClosed++; },
      async getRawFileContent(name) {
        assert.equal(name, 'qfli_toolchain/ohos-wasi.zip.sha256');
        return new Uint8Array(Buffer.from((options.corruptArchive ? '0'.repeat(64) : sha256(archive)) + '\n'));
      },
    },
  };
  const sandbox = {
    exports: {}, Map, console: { error: message => logs.push(message) },
    require(name) {
      if (name === 'libqfli_ohos_runner.so') return { default: native };
      if (name === '@ohos/flutter_ohos') return { MethodChannel, EventChannel };
      if (name === '@kit.CoreFileKit') return { fileIo: io };
      if (name === '@kit.AbilityKit') return { bundleManager: {
        getBundleInfoForSelfSync: () => ({ versionCode: 1, updateTime: 1792074309446 }),
      } };
      if (name === '@ohos.file.hash') return { default: { async hash(name, algorithm) {
        assert.equal(algorithm, 'sha256');
        if (!files.has(name)) throw new Error(`Missing digest input: ${name}`);
        return sha256(files.get(name)).toUpperCase();
      } } };
      if (name === '@ohos.zlib') return { default: { async decompressFile(name, destination) {
        assert.equal(destination, root);
        assert.deepEqual(files.get(name), archive, 'Read exactly the ZIP raw-FD slice, with partial writes');
        extractionCount++;
        if (options.duringPrepare) await options.duringPrepare({ backend, exports: sandbox.exports, context });
        if (options.cancelDuringPrepare) sandbox.exports.cancel({ argument: () => 'resource-check' });
        install();
        if (options.corruptExtraction) files.get(`${root}/${resources[1]}`)[0] ^= 1;
      } } };
      throw new Error(`Unexpected import ${name}`);
    },
  };
  vm.runInNewContext(compiled.outputText, sandbox, { filename: file });
  sandbox.exports.registerQfliNativeChannel({ dartExecutor: { getBinaryMessenger: () => ({}) } }, context);
  const args = { runId: 'resource-check', type: 'cpp', projectPath: '/project',
    entryFile: '/project/main.cpp', sources: ['/project/main.cpp'],
    activeFilePath: '/project/main.cpp', language:'cpp',
    workingDirectory: '/project', command: 'clang++', arguments: ['main.cpp', '-o', 'program'],
    documents:[new Map([['path','/project/main.cpp'],['text','// 汉字😀\r\nint main(){return bad;}\r\n']])],
    ...options.arguments };
  const method = options.analysis ? sandbox.exports.analyzeStart : options.terminal ? sandbox.exports.terminalStart : sandbox.exports.start;
  method({ argument: key => args[key], hasArgument: key => Object.hasOwn(args, key) },
    { success: value => replies.push(value), error: (...value) => errors.push(value) }, context);
  await new Promise(resolve => setImmediate(resolve));
  if (options.afterStart) await options.afterStart({ backend, exports: sandbox.exports, context, calls, replies, errors, events });
  if (options.expectBusy) {
    assert.equal(errors[0][0], 'runner_busy');
    assert.equal(calls.length, 0);
    assert.equal(extractionCount, 0);
    return;
  }
  if (options.archiveReleaseFailure) {
    assert.equal(replies[0].available, false);
    assert.equal(calls.length, 0);
    assert(backend.owner(), 'Failed preparation cleanup retains native exclusion');
    return;
  }
  if (options.invalidAnalysis) {
    assert.equal(errors[0][0],'invalid_analysis');
    assert.equal(calls.length,0);assert.equal(replies.length,0);
    return;
  }
  if (options.nativeFailure) {
    assert.equal(errors[0][0], 'QFLI_NATIVE_FAILED');
    assert.equal(errors[0][1], options.nativeFailure);
    assert.equal(replies.length, 0);
  } else if (options.corruptArchive || options.corruptExtraction) {
    assert.equal(replies[0].available, false);
    assert.equal(calls.length, 0);
    assert(logs.some(line => line.includes('QFLI_OHOS_TOOLCHAIN_PREPARE_FAILED') && line.includes('SHA256')));
    assert(!files.has(`${root}/.ready`));
  } else if (options.cancelDuringPrepare) {
    assert.equal(replies[0].available, true);
    assert.equal(calls.length, 0);
    assert.equal(events.at(-1).exitCode, 130);
  } else {
    assert.deepEqual(errors, []);
    assert.equal(replies[0].available, true);
    assert.equal(calls[1][0], options.analysis ? 'analyze' : options.terminal ? 'terminal' : 'run');
    assert.equal(calls[1][options.analysis ? 6 : options.terminal ? 6 : 5], '/cache');
    if (options.analysis) {
      assert.equal(calls[1][4],true);
      assert.equal(calls[1][5][0].text,args.documents[0].get('text'));
      method({argument:key=>args[key]},
        {success(){throw Error('busy analyzer accepted');},error:(...value)=>errors.push(value)},context);
      assert.equal(errors.pop()[0],'runner_busy');
    }
    calls[0][1].onEvent({ kind: 'stdout', text: 'one\n\npar' });
    calls[0][1].onEvent({ kind: 'stdout', text: 'tial' });
    backend.completeEditor(calls[1][1]);
    calls[0][1].onEvent({ kind: 'exit', exitCode: 7 });
    assert.deepEqual(events.filter(event => event.kind === 'stdout').map(event => event.text), ['one', '', 'partial']);
    assert.equal(events.at(-1).exitCode, 7);
    assert.equal(backend.owner(), null, 'Editor exit releases only its own verified backend');
  }
  const expectedExtractions = options.cached === false || options.staleManifest || options.corruptCache ? 1 : 0;
  assert.equal(extractionCount, options.corruptArchive ? 0 : expectedExtractions);
  if (expectedExtractions) {
    assert.equal(rawClosed, 1);
    assert(!files.has('/cache/qfli-ohos-wasi.zip'));
  }
  if (options.corruptCache) assert(logs.some(line => line.includes('QFLI_OHOS_TOOLCHAIN_CACHE_INVALID')));
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

async function flush() { for (let index = 0; index < 60; index++) await Promise.resolve(); }

// Test seam for the native ownership contract. Actual worker/FD/OS-lock proof is
// separately owned by ohos-portable-bridge-regression.py, not this mock.
function nativeBackend(options = {}) {
  let owner = null;
  const trace = [];
  function release(lease) {
    if (lease.released) return true;
    assert.equal(owner, lease, 'Stale cleanup must not unlock a successor');
    lease.released = true;
    owner = null;
    return true;
  }
  function bind(configuration, interop) {
    const lease = configuration.backendLease;
    assert.equal(owner, lease);
    assert(!lease.bound && !lease.released);
    lease.bound = true;
    const handle = { lease, interop, launched: false, finished: false, configuration };
    trace.push(['create', handle]);
    return handle;
  }
  function legacy(handle, cache) {
    assert.equal(cache, handle.lease.cache);
    handle.launched = handle.lease.launched = true;
    return true;
  }
  const api = {
    reserveBackend(cache) {
      trace.push(['reserve', cache]);
      if (owner) return null;
      return (owner = { cache, bound: false, launched: false, released: false });
    },
    releaseBackend(lease) {
      trace.push(['release', lease]);
      if (lease.released) return true;
      if (lease.launched || options.releaseFails) return false;
      return release(lease);
    },
    create: configuration => bind(configuration, false),
    createInterop: configuration => options.nullCreate ? null : bind(configuration, true),
    run: (handle, _project, _entry, _sources, cache) => legacy(handle, cache),
    analyze: (handle, _project, _entry, _cpp, _documents, cache) => legacy(handle, cache),
    terminal: (handle, _project, _cwd, _command, _argv, cache) => legacy(handle, cache),
    startInterop(handle, request) {
      trace.push(['start', handle, request]);
      assert.equal(request.cacheDirectory, handle.lease.cache);
      if (options.throwOnStart) throw new Error(options.throwOnStart);
      handle.launched = handle.lease.launched = true;
      const outcome = options.outcome ?? { exitCode: 0, text: 'ok\r\n', outputTruncated: false, artifact: new Uint8Array() };
      handle.running = (options.runGate ? options.runGate.promise : Promise.resolve(outcome)).then(value => {
        handle.finished = true;
        if (!options.stopFails && !options.retainUntilStop) release(handle.lease);
        return value;
      });
      return handle.running;
    },
    async stopAndRelease(handle) {
      trace.push(['stop', handle]);
      assert(handle.interop, 'Interop cleanup must not be used for editor handles');
      if (options.cancelOnStop && options.runGate && !handle.finished) {
        options.runGate.resolve({ exitCode: 130, text: '', outputTruncated: false, artifact: new Uint8Array() });
      }
      if (handle.running) await handle.running;
      if (options.stopFails) return { runtimeStopped: true, resourcesReleased: false };
      release(handle.lease);
      return { runtimeStopped: true, resourcesReleased: true };
    },
    cancel(handle) { trace.push(['cancel', handle]); },
    destroy(handle) {
      trace.push(['destroy', handle]);
      if (!handle.launched) release(handle.lease);
    },
  };
  return { api, trace, owner: () => owner, completeEditor: handle => { handle.finished = true; release(handle.lease); } };
}

const interopDirectory = path.join(repo, 'ohos/entry/src/main/ets/interop');
const moduleCache = new Map();
function loadInterop(filename) {
  filename = path.resolve(filename);
  if (moduleCache.has(filename)) return moduleCache.get(filename);
  // Hosted Core synchronization must precede this test. Never substitute a
  // hand-written receiver/policy stub for the exact adopted shared sources.
  assert(fs.existsSync(filename), `Hosted Core sync is required before adapter tests: ${filename}`);
  const result = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }, reportDiagnostics: true,
  });
  assert.equal(result.diagnostics.filter(d => d.category === ts.DiagnosticCategory.Error).length, 0, filename);
  const exports = {};
  moduleCache.set(filename, exports);
  vm.runInNewContext(result.outputText, {
    exports, Map, Set, Uint8Array, console,
    require(name) {
      if (name === 'libqfli_ohos_runner.so') return { default: {} }; // Every runtime test injects the native seam.
      assert(name.startsWith('.'), `Unexpected runtime dependency: ${name}`);
      const target = path.resolve(path.dirname(filename), name + '.ets');
      assert(target.startsWith(interopDirectory + path.sep));
      return loadInterop(target);
    },
  }, { filename });
  return exports;
}

function fakeClock() {
  let now = 100, next = 0;
  const timers = new Map();
  return {
    port: {
      now: () => now, epoch: () => 'host-fixture-boot',
      schedule(delay, callback) { const id = ++next; timers.set(id, { at: now + delay, callback }); return () => timers.delete(id); },
    },
    async advance(delta, serviceTimers = true) {
      now += delta;
      if (serviceTimers) for (const [id, timer] of [...timers]) if (timer.at <= now) { timers.delete(id); timer.callback(); }
      await flush();
    },
  };
}

const wasiBytes = () => new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, 0, 1, 0]);
function runtimeFixture(options = {}) {
  const adapter = loadInterop(path.join(interopDirectory, 'OhosReceiverRuntime.ets'));
  const core = loadInterop(path.join(interopDirectory, 'shared/core/index.ets'));
  const backend = options.backend ?? nativeBackend(options.native);
  const clock = options.clock ?? fakeClock();
  const trace = [], publications = [], prepGate = deferred();
  const prep = { release: true, ...(options.preparation ?? {}) };
  const request = {
    caller: { bundle: 'com.azurekiln.qflistudio', uid: 10, token: 11 },
    expectedReceiverBundle: 'com.azurekiln.qfli.cpp', sessionId: 'a'.repeat(32), sessionToken: 'b'.repeat(64),
    generation: 7, legacy: false, purpose: 'execute', language: 'cpp', entry: 'main.cpp', action: options.action ?? 'run',
    timeoutMs: 1000, stdinPresent: options.stdinPresent ?? false, stdinBytes: new Uint8Array(options.stdin ?? []),
    files: [{ path: 'main.cpp', bytes: new Uint8Array(Buffer.from('int main(){return 0;}')) }],
    argv: ['汉字😀', 'arg'], options: new Map(), flags: 1,
  };
  const context = {
    binding: { ...request, receiver: { bundle: request.expectedReceiverBundle, uid: 2, token: 3, version: '42' } },
    projectRoot: '/cache/receiver/stage', deadlineMs: clock.port.now() + 1000,
    input: {
      stdinPresent: request.stdinPresent, bytes: new Uint8Array(request.stdinBytes), eof: true,
      policy: request.action === 'compile' ? 'none' : 'request-preferred-project-input-file-fallback',
      fallback: request.action !== 'compile' && !request.stdinPresent ? 'staged-project-input-file' : 'eof',
      overlay: request.action !== 'compile' && request.stdinPresent ? 'explicit-stdin' : 'none',
    },
    previewReady() { throw new Error('No preview in the source runtime'); },
    async publishArtifacts(files) {
      trace.push('publish'); publications.push(files);
      if (options.publish) return options.publish(files);
      return { id: 'injected-grant' }; // Test seam only; the production adapter has no grant implementation.
    },
  };
  const runtime = adapter.createOhosReceiverRuntime({
    cacheDirectory: '/cache', clock: clock.port, sha256, native: backend.api,
    async prepareToolchain(control) {
      trace.push('prepare'); prep.control = control;
      assert(backend.owner(), 'Reserve before async preparation');
      if (prep.block) await prepGate.promise;
      if (prep.fail) throw new Error('preparation failed');
      return root;
    },
    async releasePreparation(control) {
      trace.push('releasePreparation');
      assert.equal(control, prep.control);
      return prep.release;
    },
  });
  return { core, runtime, request, context, backend, clock, trace, publications, prep, prepGate };
}

async function interopRegressions() {
  // Native preparation cannot start, nor publication occur, before the handle returns.
  const grant = deferred();
  const f = runtimeFixture({ action: 'compile', native: {
    outcome: { exitCode: 0, text: 'diagnostic\r\n', outputTruncated: false, artifact: wasiBytes() },
  }, publish: () => grant.promise });
  const handle = f.runtime.startRuntime(f.request, f.context);
  assert(handle && handle.completion && typeof handle.stopAndRelease === 'function');
  assert.deepEqual(f.trace, []);
  assert(f.backend.owner(), 'Reservation is synchronous');
  let completed = false;
  handle.completion.then(() => { completed = true; });
  await flush();
  assert.equal(f.publications.length, 1);
  assert.equal(completed, false, 'Successful compile waits for its asynchronous grant');
  assert.equal(f.backend.owner(), null, 'Artifact is independent of verified native cleanup');
  const artifact = f.publications[0][0];
  assert.deepEqual(Buffer.from(artifact.bytes), Buffer.from(wasiBytes()));
  assert.equal(artifact.descriptor.type, 'wasm-wasi');
  assert.equal(artifact.descriptor.abi, 'none');
  assert.equal(artifact.descriptor.runMode, 'vm');
  assert.equal(artifact.descriptor.sha256, sha256(artifact.bytes));
  grant.resolve({ id: 'grant-copy' });
  assert.equal((await handle.completion).exitCode, 0);
  assert.deepEqual({ ...await handle.stopAndRelease('completed') }, { runtimeStopped: true, resourcesReleased: true });
  assert.equal(handle.stopAndRelease('completed'), handle.stopAndRelease('completed'));
  assert.equal(f.backend.trace.filter(call => call[0] === 'stop').length, 1);

  for (const explicit of [false, true]) {
    const run = runtimeFixture({ stdinPresent: explicit, stdin: [] });
    const h = run.runtime.startRuntime(run.request, run.context);
    assert.equal((await h.completion).exitCode, 0);
    const mapped = run.backend.trace.find(call => call[0] === 'start')[2];
    assert.equal(mapped.stdinPresent, explicit);
    assert.equal(mapped.stdin.length, 0, 'Explicit empty is not absent input');
    assert.equal(mapped.entryFile, '/cache/receiver/stage/main.cpp');
    assert.deepEqual([...mapped.argv], run.request.argv);
    assert.equal(Object.hasOwn(mapped, 'sources'), false);
    assert.equal(Object.hasOwn(mapped, 'options'), false);
    await h.stopAndRelease('completed');
  }

  // Cancel-before-first-continuation never starts preparation or native work.
  const early = runtimeFixture();
  const earlyHandle = early.runtime.startRuntime(early.request, early.context);
  const earlyStop = earlyHandle.stopAndRelease('cancel');
  assert.equal((await earlyHandle.completion).exitCode, 130);
  assert.equal((await earlyStop).resourcesReleased, true);
  assert.deepEqual(early.trace, []);
  assert.equal(early.backend.trace.some(call => call[0] === 'start'), false);

  // Cancellation cannot release while preparation I/O remains live. Failure is retryable.
  const pending = runtimeFixture({ preparation: { block: true, release: false } });
  const pendingHandle = pending.runtime.startRuntime(pending.request, pending.context);
  await flush();
  let stopSettled = false;
  const pendingStop = pendingHandle.stopAndRelease('cancel');
  pendingStop.then(() => { stopSettled = true; });
  await flush();
  assert.equal(stopSettled, false);
  assert(pending.backend.owner());
  assert.equal(pending.prep.control.stopReason(), 'cancel');
  let notified = 0;
  pending.prep.control.onStop(reason => { assert.equal(reason, 'cancel'); notified++; });
  assert.equal(notified, 1, 'Late preparation subscribers receive latched stop');
  pending.prepGate.resolve();
  assert.deepEqual({ ...await pendingStop }, { runtimeStopped: true, resourcesReleased: false });
  assert(pending.backend.owner());
  assert.equal(pending.backend.trace.some(call => call[0] === 'start'), false);
  pending.prep.release = true;
  assert.equal((await pendingHandle.stopAndRelease('cancel')).resourcesReleased, true);
  assert.equal(pending.backend.owner(), null);

  const failedPreparation = runtimeFixture({ preparation: { fail: true, release: false } });
  const failedHandle = failedPreparation.runtime.startRuntime(failedPreparation.request, failedPreparation.context);
  assert.equal((await failedHandle.completion).reason, 'receiver_error');
  assert.equal((await failedHandle.stopAndRelease('receiver_error')).resourcesReleased, false);
  failedPreparation.prep.release = true;
  assert.equal((await failedHandle.stopAndRelease('receiver_error')).resourcesReleased, true);

  // Original deadline is checked even when the JS timer callback has not run.
  const deadline = runtimeFixture({ preparation: { block: true } });
  const deadlineHandle = deadline.runtime.startRuntime(deadline.request, deadline.context);
  await flush();
  await deadline.clock.advance(1000, false);
  deadline.prepGate.resolve();
  assert.equal((await deadlineHandle.completion).exitCode, 124);
  assert.equal(deadline.backend.trace.some(call => call[0] === 'start'), false);
  assert.equal((await deadlineHandle.stopAndRelease('timeout')).resourcesReleased, true);
  const budget = runtimeFixture({ preparation: { block: true } });
  const budgetHandle = budget.runtime.startRuntime(budget.request, budget.context);
  await flush(); await budget.clock.advance(137, false); budget.prepGate.resolve();
  await budgetHandle.completion;
  assert.equal(budget.backend.trace.find(call => call[0] === 'start')[2].timeoutMs, 863);
  await budgetHandle.stopAndRelease('completed');

  const nativeOptions = { stopFails: true };
  const failedNative = runtimeFixture({ native: nativeOptions });
  const failedNativeHandle = failedNative.runtime.startRuntime(failedNative.request, failedNative.context);
  await failedNativeHandle.completion;
  assert.equal((await failedNativeHandle.stopAndRelease('completed')).resourcesReleased, false);
  assert(failedNative.backend.owner());
  nativeOptions.stopFails = false;
  assert.equal((await failedNativeHandle.stopAndRelease('completed')).resourcesReleased, true);

  for (const code of ['QFLI_INTEROP_INVALID', 'QFLI_INTEROP_BUSY']) {
    const thrown = runtimeFixture({ native: { throwOnStart: code } });
    const h = thrown.runtime.startRuntime(thrown.request, thrown.context);
    assert.equal((await h.completion).reason, 'receiver_error');
    assert.equal((await h.stopAndRelease('receiver_error')).resourcesReleased, true);
    assert.equal(thrown.backend.owner(), null);
  }
  const noHandle = runtimeFixture({ native: { nullCreate: true } });
  const noHandleRun = noHandle.runtime.startRuntime(noHandle.request, noHandle.context);
  await noHandleRun.completion;
  assert.equal((await noHandleRun.stopAndRelease('receiver_error')).resourcesReleased, true);

  const flood = runtimeFixture({ native: { outcome: {
    exitCode: 7, text: '汉'.repeat(1365) + '😀discarded', outputTruncated: false, artifact: new Uint8Array(),
  } } });
  const floodHandle = flood.runtime.startRuntime(flood.request, flood.context);
  const output = await floodHandle.completion;
  assert.equal(output.exitCode, 7);
  assert.equal(Buffer.byteLength(output.text), 4095);
  assert.equal(output.outputTruncated, true);
  await floodHandle.stopAndRelease('completed');

  const rejectedGrant = runtimeFixture({ action: 'compile', native: {
    outcome: { exitCode: 0, text: '', outputTruncated: false, artifact: wasiBytes() },
  }, publish: async () => { await Promise.resolve(); throw new Error('grant copy failed'); } });
  const rejectedHandle = rejectedGrant.runtime.startRuntime(rejectedGrant.request, rejectedGrant.context);
  assert.equal((await rejectedHandle.completion).reason, 'receiver_error');
  assert.equal((await rejectedHandle.stopAndRelease('receiver_error')).resourcesReleased, true);
  const publicationGate = deferred();
  const cancelledGrant = runtimeFixture({ action: 'compile', native: {
    outcome: { exitCode: 0, text: '', outputTruncated: false, artifact: wasiBytes() },
  }, publish: () => publicationGate.promise });
  const cancelledGrantHandle = cancelledGrant.runtime.startRuntime(cancelledGrant.request, cancelledGrant.context);
  await flush();
  let grantStopSettled = false;
  const grantStop = cancelledGrantHandle.stopAndRelease('cancel');
  grantStop.then(() => { grantStopSettled = true; }); await flush();
  assert.equal(grantStopSettled, false, 'Do not abandon in-flight artifact storage');
  publicationGate.resolve({ id: 'owned-copy' });
  assert.equal((await cancelledGrantHandle.completion).exitCode, 130);
  assert.equal((await grantStop).resourcesReleased, true);

  for (const mutate of [
    f => f.request.options.set('sources', ['other.cpp']),
    f => { f.context.binding = { ...f.context.binding, generation: 8 }; },
    f => { f.context.binding = { ...f.context.binding, sessionToken: 'c'.repeat(64) }; },
    f => { f.context.input = { ...f.context.input, eof: false }; },
  ]) {
    const invalid = runtimeFixture(); mutate(invalid);
    assert.throws(() => invalid.runtime.startRuntime(invalid.request, invalid.context), /bad_request/);
    assert.equal(invalid.backend.owner(), null);
  }

  // Real editor preparation and the adapter share the same injected backend,
  // including when the other caller is in its asynchronous preparation phase.
  const interopFirst = runtimeFixture({ preparation: { block: true } });
  const interopFirstHandle = interopFirst.runtime.startRuntime(interopFirst.request, interopFirst.context);
  await flush();
  for (const mode of [{}, { analysis: true }, { terminal: true }]) {
    await scenario({ backend: interopFirst.backend, expectBusy: true, ...mode });
  }
  const firstStop = interopFirstHandle.stopAndRelease('cancel'); interopFirst.prepGate.resolve(); await firstStop;
  const shared = nativeBackend();
  let blockedInterop;
  await scenario({ backend: shared, cached: false, async duringPrepare() {
    blockedInterop = runtimeFixture({ backend: shared });
    const h = blockedInterop.runtime.startRuntime(blockedInterop.request, blockedInterop.context);
    assert.equal((await h.completion).text, 'runner_busy');
    assert.equal((await h.stopAndRelease('receiver_error')).resourcesReleased, true);
    assert(shared.owner(), 'Busy interop cannot release editor preparation');
  }, async afterStart({ exports, context, calls, events }) {
    const editorOwner = shared.owner();
    exports.cancel({ argument: () => 'stale-run-id' });
    calls[0][1].onEvent({ kind: 'stdout', text: '' });
    assert.equal(shared.owner(), editorOwner, 'Stale editor cancellation keeps the current owner');
    const busy = runtimeFixture({ backend: shared });
    const h = busy.runtime.startRuntime(busy.request, busy.context);
    assert.equal((await h.completion).text, 'runner_busy');
    await h.stopAndRelease('receiver_error');
    assert.equal(shared.owner(), editorOwner);
    assert(events.every(event => event.runId === 'resource-check'));
  } });
  assert.deepEqual(blockedInterop.trace, []);
  await scenario({ cached: false, archiveReleaseFailure: true });

  const activeGate = deferred();
  const active = runtimeFixture({ native: { runGate: activeGate, cancelOnStop: true } });
  const activeHandle = active.runtime.startRuntime(active.request, active.context);
  await flush();
  assert(active.backend.trace.some(call => call[0] === 'start'));
  const activeStop = activeHandle.stopAndRelease('cancel');
  assert.equal(active.backend.trace.filter(call => call[0] === 'stop').length, 1, 'Request native cancellation before awaiting completion');
  assert.equal((await activeHandle.completion).exitCode, 130);
  assert.equal((await activeStop).resourcesReleased, true);

  await coreRuntimeRegression();
  console.log('PASS: actual CPP runtime adapter synchronous handle, original deadlines, finite input mapping, preparation/native cleanup retries, bounded text, independent artifact bytes and asynchronous grant failure.');
}

async function coreRuntimeRegression() {
  const f = runtimeFixture({ action: 'compile', native: {
    outcome: { exitCode: 0, text: 'fast compile\n', outputTruncated: false, artifact: wasiBytes() },
  } });
  const replies = [], retained = new Map(), trace = [], grantGate = deferred();
  const bundle = f.request.expectedReceiverBundle;
  const capabilities = JSON.stringify({ schema: 1, protocol: 'qfli-toolchain/1', revision: 1,
    language: 'cpp', languages: ['c', 'cpp'], platforms: {
      android: { actions: [], commands: {}, delivery: 'none', presentation: 'caller', nestedPath: false },
      ohos: { actions: [{ action: 'compile', languages: ['c', 'cpp'], engine: 'clang-22.1.0-wasi', mode: 'artifact',
        inputs: ['source'], outputs: ['wasm-wasi'], acceptedExtensions: ['.c', '.cc', '.cpp', '.cxx'], stdinPolicy: 'none', commands: [] }],
      commands: {}, delivery: 'final', presentation: 'receiver', nestedPath: false },
    } });
  const host = f.core.createInteropReceiverHost({
    receiverBundle: bundle, studioBridgeAction: 'fixture.fixed.reply', clock: f.clock.port, sha256,
    readOwnIdentity: async () => ({ bundle, uid: 2, token: 3, version: '42' }),
    readCapabilities: () => capabilities,
    hasInputReadGrant: flags => flags === 1, // Injected host seam, not proof of an OS permission.
    async createStage(binding) {
      return { binding, projectRoot: '/cache/receiver/core-stage', fresh: true,
        readArchive: async () => f.request.files.map(file => ({ ...file, kind: 'regular' })),
        materialize: async () => {}, prepareInput: async input => { assert.equal(input.policy, 'none'); },
        release: async () => { trace.push('stage.release'); return true; },
      };
    },
    startRuntime: (request, context) => f.runtime.startRuntime(request, context),
    replyToStudio: async reply => { replies.push(reply); },
    grants: {
      async create(binding, files, createdAt, expiresAt) {
        trace.push('grant.create');
        assert.equal(expiresAt - createdAt, 900000);
        assert.equal(binding.generation, 7);
        await grantGate.promise;
        const bytes = new Uint8Array(files[0].bytes);
        retained.set('program.wasm', bytes);
        return { id: 'owned-output', uri: 'file://fixture/output', size: bytes.length, sha256: sha256(bytes) };
      },
      persist: async () => { trace.push('grant.persist'); }, recover: async () => [],
      // The real third-party revoke port is unresolved. A test must fail closed
      // if exercised, never teach production a successful empty revoke.
      revoke: async () => { throw new Error('fixture has no OS revocation authority'); },
      deleteOwnedData: async () => { retained.clear(); },
    },
  });
  function want(purpose) {
    const execute = purpose === 'execute';
    const files = execute ? JSON.stringify(f.request.files.map(file => ({ path: file.path,
      content: Buffer.from(file.bytes).toString('base64') }))) : '[]';
    const parameters = new Map([
      [f.core.CALLER_BUNDLE_KEY, 'com.azurekiln.qflistudio'], [f.core.CALLER_UID_KEY, 10], [f.core.CALLER_TOKEN_KEY, 11],
      ['protocol', 'qfli-interop/1'], ['sessionId', f.request.sessionId], ['sessionToken', f.request.sessionToken],
      ['generation', 7], ['extensionRevision', '1'], ['expectedReceiverBundle', bundle], ['purpose', purpose],
      ['language', 'cpp'], ['entry', execute ? 'main.cpp' : ''], ['action', execute ? 'compile' : 'analyze'],
      ['stdin', ''], ['stdinPresent', false], ['timeoutMs', '1000'], ['callerBundle', 'com.azurekiln.qflistudio'],
      ['bridgeAction', 'fixture.fixed.reply'], ['files', files], ['filesDigest', sha256(Buffer.from(files))],
    ]);
    if (execute) { parameters.set('argvJson', '[]'); parameters.set('optionsJson', '{}'); }
    return execute ? { parameters, uri: 'file://fixture/input.zip', flags: 1 } : { parameters };
  }
  assert.equal(await host.onColdStart(want('capabilities')), 'replied');
  replies.length = 0;
  await host.onReady();
  assert.equal(await host.onWarmWant(want('execute')), 'started');
  await flush();
  assert(trace.includes('grant.create'));
  assert.equal(replies.length, 0, 'Fast native completion cannot race final grant delivery');
  grantGate.resolve(); await flush();
  assert.equal(replies.length, 1);
  const parameters = replies[0].parameters;
  assert.equal(parameters.get('sessionId'), f.request.sessionId);
  assert.equal(parameters.get('sessionToken'), f.request.sessionToken);
  assert.equal(parameters.get('generation'), 7);
  assert.equal(parameters.get('seq'), '1');
  const result = JSON.parse(parameters.get('resultJson'));
  assert.equal(result.status, 'completed');
  assert.equal(result.confirmedStop, true);
  assert.equal(result.exitCode, 0);
  assert(parameters.has('artifactGrantJson'));
  assert(trace.includes('stage.release'));
  assert.deepEqual(Buffer.from(retained.get('program.wasm')), Buffer.from(wasiBytes()), 'Grant copy survives runtime/stage cleanup');
  await host.dispose();
  assert(retained.has('program.wasm'), 'Receiver disposal does not revoke the independent live grant');
}

// An unresolved mocked Promise does not keep Node alive. Reject premature
// event-loop exhaustion instead of reporting success without finishing cases.
let suiteSettled = false;
process.once('beforeExit', () => {
  if (!suiteSettled) {
    console.error('FAIL: ArkTS regression exited with an unresolved test operation.');
    process.exitCode = 1;
  }
});

(async () => {
  for (const libraryPath of ['libs/arm64', './libs/arm64/', '/installed/libs', undefined, null, '']) {
    await scenario({ libraryPath });
  }
  await scenario({ cached: false });
  await scenario({ cached: false, corruptArchive: true });
  await scenario({ cached: false, corruptExtraction: true });
  await scenario({ corruptCache: true });
  for (const staleManifest of [{ llvmVersion: '15.0.7' }, { wasiSdkVersion: '32.0' },
    { targetTriple: 'aarch64-unknown-linux-ohos' }, { jit: true }, { execution: 'jit' }, { resources: [] },
    { supportedTargets: ['wasm32-unknown-wasip1'] }, { maxWorkerThreads: 0 }, { threading: 'disabled' }]) {
    await scenario({ staleManifest });
  }
  await scenario({ cached: false, cancelDuringPrepare: true });
  await scenario({ nativeFailure: 'native WASI initialization /files/resource: permission denied' });
  await scenario({analysis:true});
  await scenario({terminal:true});
  await interopRegressions();
  await scenario({analysis:true,cached:false,cancelDuringPrepare:true});
  for (const arguments_ of [{language:'python'}, {documents:[]},
    {documents:[{path:'/project/main.cpp',text:'not codec Maps'}]},
    {documents:[new Map([['path','/project/main.cpp'],['text','x'.repeat(4*1024*1024+1)]])]},
    {documents:[new Map([['path','/project/main.cpp'],['text','null\0byte']])]}]) {
    await scenario({analysis:true,invalidAnalysis:true,arguments:arguments_});
  }
  console.log('PASS: actual ArkTS compile-only analyzer dispatch, exact codec Map snapshots, busy/preparation cancellation and pre-allocation bounds.');
  console.log('PASS: actual ArkTS WASI startup, signed archive/key-file SHA256, raw-FD slices, cache repair, cancellation, native errors and output/exit preservation.');
})().then(() => { suiteSettled = true; }, error => {
  suiteSettled = true;
  console.error(error);
  process.exitCode = 1;
});
