#!/usr/bin/env python3
"""Exercise the actual OHOS portable NAPI bridge with real host Clang/WasmEdge."""
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import tempfile

root = pathlib.Path(__file__).resolve().parents[3]
compiler_build = pathlib.Path(os.environ.get('QFLI_COMPILER_BUILD', root / 'native/build/compiler-linux'))
runtime_build = pathlib.Path(os.environ.get('QFLI_RUNTIME_BUILD', root / 'native/build/portable-linux-eh'))
sdk = pathlib.Path(os.environ.get('WASI_SDK', root / 'native/build/portable-deps/wasi-sdk-33.0-x86_64-linux'))
node = shutil.which('node') or str(root / 'native/build/emsdk-4.0.23/node/22.16.0_64bit/bin/node')
node_headers = pathlib.Path('/usr/include/node')
if not (node_headers / 'node_api.h').is_file():
    node_headers = root / 'native/build/emsdk-4.0.23/node/22.16.0_64bit/include/node'
assert pathlib.Path(node).is_file() and (node_headers / 'node_api.h').is_file(), 'Actual Node NAPI is required'


def flags(build, target):
    text = (build / f'CMakeFiles/{target}.dir/flags.make').read_text()
    result = []
    for line in text.splitlines():
        if line.startswith(('CXX_DEFINES =', 'CXX_INCLUDES =')):
            result.extend(shlex.split(line.partition('=')[2]))
    return result


def archives(build, target, own):
    words = shlex.split((build / f'CMakeFiles/{target}.dir/link.txt').read_text())
    return [str(build / word) for word in words if word.endswith('.a') and word != own]


with tempfile.TemporaryDirectory(prefix='qfli-ohos-portable-', delete=not bool(os.environ.get('QFLI_KEEP_TEST_BUILD'))) as temporary:
    work = pathlib.Path(temporary)
    print(f'Actual NAPI test artifacts: {work}', flush=True)
    (work / 'napi').mkdir()
    (work / 'napi/native_api.h').write_text('#include <node_api.h>\n')
    objects = []
    for source, build, target in [
        (root / 'native/compiler/compiler.cpp', compiler_build, 'qfli_compiler'),
        (root / 'native/portable/wasm_runtime.cpp', runtime_build, 'qfli_wasm'),
    ]:
        output = work / f'{target}.o'
        subprocess.run(['clang++-18', '-std=c++17', '-O2', '-fPIC', *flags(build, target),
                        '-c', str(source), '-o', str(output)], check=True)
        objects.append(str(output))
    addon = work / 'portable.node'
    subprocess.run([
        'clang++-18', '-std=c++17', '-shared', '-fPIC', '-pthread', '-fuse-ld=lld', '-O2', '-Wall', '-Wextra',
        '-Werror', '-Wno-deprecated-declarations', '-I', str(work), '-I', str(node_headers),
        str(root / 'ohos/entry/src/main/cpp/qfli_ohos_portable.cpp'), *objects,
        *archives(compiler_build, 'qfli_compiler_probe', 'libqfli_compiler.a'),
        *archives(runtime_build, 'qfli_wasm_probe', 'libqfli_wasm.a'),
        '-Wl,--exclude-libs,ALL', '-lrt', '-ldl', '-lm', '-o', str(addon),
    ], check=True)
    resources = work / 'resources'
    resources.mkdir()
    for item in ['share', 'lib']:
        (resources / item).symlink_to(sdk / item, target_is_directory=True)
    (resources / 'toolchain.json').write_text(json.dumps({'formatVersion': 2, 'wasiSdkVersion': '33.0'}))
    script = work / 'test.cjs'
    script.write_text(r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const native = require(process.argv[2]);
const base = process.argv[3], sdk = process.argv[4];
const fixtures = process.argv[5];
const project = path.join(base, 'project with spaces'), cache = path.join(base, 'cache');
fs.mkdirSync(project); fs.mkdirSync(cache);
const originalCwd = process.cwd();
let serial = 0;
function options(callback) { return {toolchainRoot: sdk, onEvent: callback}; }
function verifyCleanup() {
  assert.deepEqual(fs.readdirSync(cache), []);
  assert.equal(process.cwd(), originalCwd);
}
async function run(source, {extension = 'c', files = {}, selected, mode} = {}) {
  for (const name of fs.readdirSync(project)) fs.rmSync(path.join(project, name), {recursive:true, force:true});
  const entry = path.join(project, `main.${extension}`);
  fs.writeFileSync(entry, source);
  for (const [name, text] of Object.entries(files)) {
    const filename = path.join(project, name); fs.mkdirSync(path.dirname(filename), {recursive:true});
    fs.writeFileSync(filename, text);
  }
  const runId = serial + 1;
  return await new Promise((resolve, reject) => {
    // The event callback retains only this holder, not a separate external.
    // GC mode clears it before this synchronous Promise executor unwinds.
    const owner = { handle: null };
    let out = '', err = '', exits = 0, cancelSent = false, settled = false;
    let gcPump = null, gcTurns = 0;
    function stopGcPump() {
      if (gcPump !== null) clearTimeout(gcPump);
      gcPump = null;
    }
    function fail(error) {
      stopGcPump(); clearTimeout(timer);
      if (settled) throw error;
      settled = true; reject(error);
    }
    const timer = setTimeout(() => {
      try {
        if (mode !== 'gc' && owner.handle) native.cancel(owner.handle);
      } finally {
        fail(Error(`run ${runId} (${mode ?? 'normal'}) timed out; GC turns=${gcTurns}`));
      }
    }, 20000);
    function collectOnNextTurn() {
      gcPump = null;
      if (settled) return;
      try { global.gc(); ++gcTurns; }
      catch (error) { fail(error); return; }
      // Allow deferred native finalizers and worker events between collections.
      // Bound both collection attempts and the original 20-second wait.
      if (!settled && gcTurns < 800) gcPump = setTimeout(collectOnNextTurn, 25);
    }
    try {
      owner.handle = native.create(options(event => {
        try {
          if (event.kind === 'stdout') {
            out += event.text;
            if (mode === 'output-cancel' && !cancelSent && out.includes('started')) {
              cancelSent = true; native.cancel(owner.handle);
            }
          } else if (event.kind === 'stderr') err += event.text;
          else if (event.kind === 'exit') {
            stopGcPump(); clearTimeout(timer);
            assert.equal(++exits, 1); verifyCleanup();
            if (mode !== 'gc' && owner.handle) {
              native.destroy(owner.handle); native.destroy(owner.handle); native.cancel(owner.handle);
            }
            settled = true; resolve({code:event.exitCode, out, err});
          } else fail(Error(`Unexpected event: ${JSON.stringify(event)}`));
        } catch (error) { fail(error); }
      }));
      if (mode === 'pre-cancel') native.cancel(owner.handle);
      const sources = selected ? selected.map(name => path.join(project,name)) :
        [entry, ...Object.keys(files).filter(name => /\.(?:c|cc|cpp|cxx)$/i.test(name)).map(name => path.join(project,name))];
      if (serial === 0) assert.equal(native.run(owner.handle, project, entry, [], cache), false);
      assert.equal(native.run(owner.handle, project, entry, sources, cache), true);
      assert.equal(native.run(owner.handle, project, entry, sources, cache), false);
      ++serial;
      if (mode === 'compile-cancel') setTimeout(() => native.cancel(owner.handle), 30);
      if (mode === 'destroy') { native.destroy(owner.handle); native.destroy(owner.handle); native.cancel(owner.handle); }
      if (mode === 'gc') {
        assert.equal(typeof global.gc, 'function', 'GC lifecycle coverage requires --expose-gc');
        owner.handle = null;
        // Do not assume a same-turn collection finalizes a just-returned NAPI
        // external. Only GC/finalization may stop this case: no cancel/destroy.
        gcPump = setTimeout(collectOnNextTurn, 0);
      }
    } catch (error) { fail(error); }
  });
}
(async () => {
  assert.throws(() => native.create({toolchainRoot:'relative', onEvent(){}}), error => error.code === 'QFLI_NATIVE_INIT');
  assert.throws(() => native.create({...options(() => {}), onEvent:false}), /onEvent/);
  assert.throws(() => native.create({toolchainRoot:base, onEvent(){}}), /missing readable WASI SDK resource/);
  const getterError = Error('original getter');
  const badOptions = {get toolchainRoot(){throw getterError;}, onEvent(){}};
  assert.throws(() => native.create(badOptions), error => error === getterError);
  const entry = path.join(project,'validation.c'); fs.writeFileSync(entry,'int main(void){return 0;}');
  const outside = path.join(base,'outside.c'); fs.writeFileSync(outside,'int main(void){return 0;}');
  const escape = path.join(project,'escape.c'); fs.symlinkSync(outside,escape);
  let validationHandle = native.create(options(() => {}));
  for (const sources of [[], [outside], [escape], [entry,entry]]) {
    assert.equal(native.run(validationHandle,project,entry,sources,cache),false);
  }
  assert.equal(native.run(validationHandle,project,entry,[entry],outside),false);
  native.destroy(validationHandle); native.destroy(validationHandle); native.cancel(validationHandle);
  assert.equal(native.run(validationHandle,project,entry,[entry],cache),false);
  validationHandle = null; global.gc();
  console.log('PASS: actual NAPI initialization, preserved JS errors, canonical source validation and idempotent lifecycle');

  let result = await run('#include <stdio.h>\nint main(void){puts("native C");return 7;}');
  assert.deepEqual(result,{code:7,out:'native C\n',err:''});
  result = await run(`#include <iostream>
#include <vector>
#include <numeric>
#include <stdexcept>
struct Guard { ~Guard(){ std::cout << "destroyed\\n"; } };
int main(){try{Guard g;throw std::runtime_error("exception");}
catch(const std::exception &e){std::vector<int> v{10,12,20};std::cout<<e.what()<<" "<<std::accumulate(v.begin(),v.end(),0)<<"\\n";}}`,{extension:'cpp'});
  assert.deepEqual(result,{code:0,out:'destroyed\nexception 42\n',err:''});
  result = await run('#include <stdio.h>\n#include <math.h>\n#include "answer.h"\nint main(void){double n;scanf("%lf",&n);printf("%d %.0f\\n",answer(),sqrt(n));fprintf(stderr,"separate\\n");return 17;}',{
    files:{'include/answer.h':'int answer(void);','helper.CPP':'#include <vector>\nextern "C" int answer(){return std::vector<int>{42}.at(0);}', 'input.txt':'49\n'}});
  assert.deepEqual(result,{code:17,out:'42 7\n',err:'separate\n'});
  console.log('PASS: real C17/C++20, exceptions/destructors, mixed sources/headers/math/stdin and independent stderr/status');

  result = await run('#include <stdio.h>\n#include <time.h>\nint main(void){clock_t start=clock();for(volatile int i=0;i<10000;++i){}clock_t end=clock();if(start==(clock_t)-1||end<start)return 2;puts("clock supported");}');
  assert.deepEqual(result,{code:0,out:'clock supported\n',err:''});
  result = await run('#include <setjmp.h>\n#include <stdio.h>\njmp_buf env;void jump(void){longjmp(env,42);}\nint main(void){int value=setjmp(env);if(!value)jump();printf("jump=%d\\n",value);return value==42?0:3;}');
  assert.deepEqual(result,{code:0,out:'jump=42\n',err:''});
  result = await run(`#include <setjmp.h>
#include <iostream>
#include <stdexcept>
static jmp_buf env;
static int jump(){int n=setjmp(env);if(!n)longjmp(env,0);return n;}
static int destroyed;
struct Guard{~Guard(){++destroyed;}};
int main(){int n=jump();try{Guard g;try{throw std::runtime_error("exception");}catch(...){throw;}}
catch(const std::exception &e){std::cout<<"jump="<<n<<" "<<e.what()<<" destroyed="<<destroyed<<"\\n";}
return n==1&&destroyed==1?0:4;}`,{extension:'cpp'});
  assert.deepEqual(result,{code:0,out:'jump=1 exception destroyed=1\n',err:''});
  console.log('PASS: SDK process-clock emulation, C setjmp/longjmp and C++ standard EH coexistence');

  result = await run(`#include <atomic>
#include <condition_variable>
#include <iostream>
#include <mutex>
#include <setjmp.h>
#include <stdexcept>
#include <thread>
static int jump(){jmp_buf env;int n=setjmp(env);if(!n)longjmp(env,7);return n;}
int main(){std::mutex m;std::condition_variable cv;bool go=false;std::atomic<int> sum{0};
std::thread a([&]{std::unique_lock<std::mutex> lock(m);cv.wait(lock,[&]{return go;});lock.unlock();
try{throw std::runtime_error("thread exception");}catch(...){sum.fetch_add(jump());}});
std::thread b([&]{for(int i=0;i<1000;++i)sum.fetch_add(1);});
{std::lock_guard<std::mutex> lock(m);go=true;}cv.notify_one();a.join();b.join();
std::cout<<"threads="<<sum.load()<<"\\n";return sum.load()==1007?0:5;}`,{extension:'cpp'});
  assert.deepEqual(result,{code:0,out:'threads=1007\n',err:''});
  result = await run(fs.readFileSync(path.join(fixtures,'thread_memory_grow/main.cpp'),'utf8'),{extension:'cpp'});
  assert.deepEqual(result,{code:0,out:'memory.grow pages=256 unique=256\n',err:''});
  for (const body of ['for(;;){volatile int x=0;++x;}',
                      'std::this_thread::sleep_for(std::chrono::seconds(30));']) {
    result = await run(`#include <chrono>\n#include <cstdio>\n#include <thread>\nint main(){std::thread t([]{${body}});puts("started");fflush(stdout);t.join();}`,
                       {extension:'cpp',mode:'output-cancel'});
    assert.equal(result.code,130);assert.match(result.out,/started/);
    assert.deepEqual(await run('int main(void){return 0;}'),{code:0,out:'',err:''});
  }
  console.log('PASS: real shared-memory threads, condition variables, atomics, standard EH/SjLj and all-thread CPU/sleep cancellation');

  for (const source of ['int main(void){this is invalid C;}','int missing(void);int main(void){return missing();}']) {
    result = await run(source); assert.notEqual(result.code,0); assert.equal(result.out,''); assert.match(result.err,/error:|undefined/);
    assert.deepEqual(await run('int main(void){return 0;}'),{code:0,out:'',err:''});
  }
  result = await run('int main(void){__builtin_trap();}'); assert.equal(result.code,125); assert.ok(result.err);
  assert.deepEqual(await run('int main(void){return 0;}'),{code:0,out:'',err:''});
  result = await run('#include <stdio.h>\nint main(void){puts("selected");}',{files:{'other.c':'int main(void){return 99;}'},selected:['main.c']});
  assert.deepEqual(result,{code:0,out:'selected\n',err:''});
  console.log('PASS: compiler/linker/trap diagnostics and same-process recovery, selected entry and no stale output');

  result = await run(`#include <atomic>
#include <chrono>
#include <thread>
int main(){std::atomic<bool> ready{false};
std::thread([&]{ready.store(true,std::memory_order_release);__builtin_trap();}).detach();
while(!ready.load(std::memory_order_acquire)){}
std::this_thread::sleep_for(std::chrono::milliseconds(1));return 0;}`,{extension:'cpp'});
  assert.equal(result.code,125);assert.ok(result.err);

  result = await run('#define _POSIX_C_SOURCE 200809L\n#include <stdio.h>\n#include <unistd.h>\n#include <time.h>\nint main(void){const char *s="鸿蒙😀";struct timespec delay={0,1000000};for(int i=0;i<10;i++){for(int j=0;j<10;j++){write(1,s+j,1);nanosleep(&delay,0);}}puts("");}');
  assert.deepEqual(result,{code:0,out:'鸿蒙😀'.repeat(10)+'\n',err:''});
  result = await run('#include <stdio.h>\nint main(void){for(int i=0;i<200000;i++)putchar(65);for(int i=0;i<200000;i++)fputc(66,stderr);puts("\\n\\n尾行");}');
  assert.deepEqual(result,{code:0,out:'A'.repeat(200000)+'\n\n尾行\n',err:'B'.repeat(200000)});
  console.log('PASS: independent pipe-capacity streams, UTF-8 byte splits, blank lines and final tails');

  for (const source of [
    '#include <stdio.h>\nint main(void){puts("started");fflush(stdout);for(;;){volatile int x=0;x++;}}',
    '#include <stdio.h>\n#include <unistd.h>\nint main(void){puts("started");fflush(stdout);sleep(30);}',
  ]) {
    result = await run(source,{mode:'output-cancel'}); assert.equal(result.code,130); assert.match(result.out,/started/);
    assert.deepEqual(await run('int main(void){return 0;}'),{code:0,out:'',err:''});
  }
  result = await run('int main(void){for(;;){}}',{mode:'pre-cancel'}); assert.equal(result.code,130);
  const hugeSource = Array.from({length:120000},(_,i)=>`int variable_${i}=${i};`).join('\n')+'\nint main(void){return 0;}';
  result = await run(hugeSource,{mode:'compile-cancel'}); assert.equal(result.code,130);
  for (const mode of ['destroy','gc']) {
    result = await run('int main(void){for(;;){}}',{mode}); assert.equal(result.code,130);
  }
  assert.deepEqual(await run('int main(void){return 0;}'),{code:0,out:'',err:''});
  console.log('PASS: real compiler/CPU/sleep/pre-start cancellation, destroy/GC during worker and successful fresh run');
  async function terminal(command, argv, {cwd=project, cancelOnOutput=false} = {}) {
    return await new Promise((resolve, reject) => {
      let out='', err='', exits=0, cancelled=false;
      const handle=native.create(options(event => {
        if(event.kind==='stdout') {
          out+=event.text;
          if(cancelOnOutput && !cancelled && out.includes('started')) { cancelled=true; native.cancel(handle); }
        } else if(event.kind==='stderr') err+=event.text;
        else if(event.kind==='exit') {
          clearTimeout(timer); assert.equal(++exits,1); verifyCleanup(); native.destroy(handle);
          resolve({code:event.exitCode,out,err});
        }
      }));
      const timer=setTimeout(()=>{native.cancel(handle);reject(Error(`terminal timed out: ${command} ${argv}`));},20000);
      assert.equal(native.terminal(handle,project,cwd,command,argv,cache),true);
      assert.equal(native.terminal(handle,project,cwd,command,argv,cache),false);
    });
  }
  result=await terminal('clang',['--version']); assert.equal(result.code,0); assert.match(result.out,/22\.1\.0/); assert.equal(result.err,'');
  result=await terminal('clang',['--help']); assert.equal(result.code,0); assert.match(result.out,/clang/i);
  fs.writeFileSync(path.join(project,'preprocess.c'),'#define ANSWER 42\nint main(void){return ANSWER;}');
  result=await terminal('clang',['-E','preprocess.c']);
  assert.equal(result.code,0); assert.equal(result.err,''); assert.match(result.out,/int main\(void\)\{return 42;\}/);
  assert.doesNotMatch(result.out,/#define ANSWER/);
  fs.writeFileSync(path.join(project,'cpp-with-c-extension.c'),'#include <cstdio>\n#include <vector>\nint main(){std::vector<int> v{2,3,5};std::printf("C extension as C++=%zu\\n",v.size());}');
  assert.deepEqual(await terminal('clang++',['-std=c++20','cpp-with-c-extension.c','-o','cpp-with-c-extension']),{code:0,out:'',err:''});
  assert.deepEqual(await terminal('./cpp-with-c-extension',[]),{code:0,out:'C extension as C++=3\n',err:''});
  fs.writeFileSync(path.join(project,'terminal.c'),'#include <stdio.h>\nint main(int argc,char **argv){printf("terminal-%s\\n",argc>1?argv[1]:"C");return 0;}');
  assert.deepEqual(await terminal('clang',['-std=c17','terminal.c','-o','terminal-program']),{code:0,out:'',err:''});
  assert.deepEqual(await terminal('./terminal-program',[]),{code:0,out:'terminal-C\n',err:''});
  assert.deepEqual(await terminal('./terminal-program',['argument with spaces']),{code:0,out:'terminal-argument with spaces\n',err:''});
  assert.deepEqual(await terminal('clang',['-c','terminal.c','-o','terminal.o']),{code:0,out:'',err:''});
  assert.deepEqual(await terminal('clang',['terminal.o','-o','relinked']),{code:0,out:'',err:''});
  assert.deepEqual(await terminal('./relinked',[]),{code:0,out:'terminal-C\n',err:''});
  fs.writeFileSync(path.join(project,'quoted source.c'),'#ifndef VALUE\n#error missing define\n#endif\nint main(void){return VALUE;}');
  assert.deepEqual(await terminal('clang',['-DVALUE=7','quoted source.c','-o','quoted program']),{code:0,out:'',err:''});
  assert.deepEqual(await terminal('./quoted program',[]),{code:7,out:'',err:''});
  fs.writeFileSync(path.join(project,'terminal.cpp'),'#include <iostream>\n#include <vector>\n#include <stdexcept>\nint main(){try{throw std::runtime_error("terminal-Cpp");}catch(const std::exception &e){std::cout<<e.what()<<"="<<std::vector<int>{2,3,5}.size()<<"\\n";}}');
  assert.deepEqual(await terminal('clang++',['-std=c++20','terminal.cpp','-o','cpp-program']),{code:0,out:'',err:''});
  assert.deepEqual(await terminal('./cpp-program',[]),{code:0,out:'terminal-Cpp=3\n',err:''});
  fs.writeFileSync(path.join(project,'broken.c'),'int main(void){broken source;}');
  result=await terminal('clang',['broken.c','-o','broken']); assert.equal(result.code,1); assert.match(result.err,/error:/);
  assert.deepEqual(await terminal('./terminal-program',[]),{code:0,out:'terminal-C\n',err:''});
  const subdir=path.join(project,'nested'); fs.mkdirSync(subdir);
  fs.writeFileSync(path.join(subdir,'nested.c'),'int main(void){return 9;}');
  assert.deepEqual(await terminal('clang',['nested.c','-o','nested-program'],{cwd:subdir}),{code:0,out:'',err:''});
  assert.deepEqual(await terminal('./nested-program',[],{cwd:subdir}),{code:9,out:'',err:''});
  fs.writeFileSync(path.join(project,'loop.c'),'#include <stdio.h>\nint main(void){puts("started");fflush(stdout);for(;;){}}');
  assert.deepEqual(await terminal('clang',['loop.c','-o','loop']),{code:0,out:'',err:''});
  result=await terminal('./loop',[],{cancelOnOutput:true}); assert.equal(result.code,130); assert.match(result.out,/started/);
  assert.deepEqual(await terminal('./terminal-program',[]),{code:0,out:'terminal-C\n',err:''});
  const invalidTerminal=native.create(options(()=>{}));
  assert.equal(native.terminal(invalidTerminal,project,base,'clang',[],cache),false);
  assert.equal(native.terminal(invalidTerminal,project,project,'sh',[],cache),false);
  assert.equal(native.terminal(invalidTerminal,project,project,'clang',[1],cache),false);
  fs.symlinkSync(outside,path.join(project,'escape-program'));
  assert.equal(native.terminal(invalidTerminal,project,project,'./escape-program',[],cache),false);
  native.destroy(invalidTerminal);
  console.log('PASS: actual terminal version/help, preprocessing to stdout, clang++ C-extension input, C/C++/EH, object linking, argv, cwd, quoted paths/defines, diagnostics, cancel/recovery and confinement');
  await require(path.join(fixtures,'../../../native/toolchain/tests/code-analysis-regression.cjs'))(native,project,cache,sdk);

  const { Worker } = require('node:worker_threads');
  const { promisify } = require('node:util');
  const execFile = promisify(require('node:child_process').execFile);
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  function resetInterop(source, extension='c', files={}) {
    for(const name of fs.readdirSync(project)) fs.rmSync(path.join(project,name),{recursive:true,force:true});
    const entry=path.join(project,`interop.${extension}`);
    fs.writeFileSync(entry,source);
    for(const [name,text] of Object.entries(files)) {
      const filename=path.join(project,name);fs.mkdirSync(path.dirname(filename),{recursive:true});fs.writeFileSync(filename,text);
    }
    return entry;
  }
  async function awaitGuest(marker='started') {
    const deadline=Date.now()+10000;
    while(!fs.existsSync(path.join(project,marker))) {
      assert.ok(Date.now()<deadline,'actual guest must reach cancellation boundary');await delay(5);
    }
  }
  function interopRequest(entry, overrides={}) {
    return {action:'run',projectPath:project,entryFile:entry,cacheDirectory:cache,
      stdinPresent:false,stdin:new Uint8Array(),argv:[],timeoutMs:15000,...overrides};
  }
  function interopHandle() {
    const lease=native.reserveBackend(cache);assert.ok(lease);
    return {lease,handle:native.createInterop({toolchainRoot:sdk,backendLease:lease})};
  }
  async function invokeInterop(entry, overrides={}, beforeAwait) {
    const owned=interopHandle();
    // Another operation/runtime must not gain unbounded pool occupancy: even
    // UV_THREADPOOL_SIZE=1 must allow start followed immediately by a stop wait.
    const pending=native.startInterop(owned.handle,interopRequest(entry,overrides));
    assert.ok(pending instanceof Promise);
    assert.equal(native.releaseBackend(owned.lease),false,'a launched lease cannot bypass cleanup');
    if(beforeAwait) await beforeAwait(owned,pending);
    const outcome=await pending;
    assert.ok(Buffer.byteLength(outcome.text,'utf8')<=4096);
    assert.ok(outcome.artifact instanceof Uint8Array);
    const stopped=await native.stopAndRelease(owned.handle);
    assert.deepEqual(stopped,{runtimeStopped:true,resourcesReleased:true});
    assert.deepEqual(await native.stopAndRelease(owned.handle),stopped);
    verifyCleanup();
    return outcome;
  }
  const inspectInput='#include <stdio.h>\nint main(int n,char **v){int c=getchar();printf("%d:%s:%s\\n",n,n>1?v[1]:"none",c==EOF?"EOF":c==88?"X":"other");return 0;}';
  let interopEntry=resetInterop(inspectInput,'c',{'input.txt':'X\n','other.c':'int main(void){return 99;}'});
  result=await invokeInterop(interopEntry,{argv:['space 鸿蒙😀'],stdinPresent:true,stdin:new Uint8Array()});
  assert.equal(result.exitCode,0);assert.equal(result.text,'2:space 鸿蒙😀:EOF\n');assert.equal(result.artifact.length,0);
  result=await invokeInterop(interopEntry,{argv:['arg']});assert.equal(result.text,'2:arg:X\n');
  result=await invokeInterop(interopEntry,{stdinPresent:true,stdin:Uint8Array.from([88,10])});assert.equal(result.text,'1:none:X\n');
  const mutableInput=Uint8Array.from([88]);
  result=await invokeInterop(interopEntry,{stdinPresent:true,stdin:mutableInput},async()=>{mutableInput[0]=89;});
  assert.equal(result.text,'1:none:X\n','native input bytes freeze before the async worker starts');
  const fallbackEntry=resetInterop('#include <stdio.h>\nint main(void){FILE*f=fopen("input.txt","a");fputs("Y",f);fclose(f);int n=0;while(getchar()!=EOF)++n;printf("%d\\n",n);}', 'c', {'input.txt':'X'});
  result=await invokeInterop(fallbackEntry);assert.equal(result.text,'1\n','guest appends cannot extend finite captured stdin');
  interopEntry=resetInterop(inspectInput);
  result=await invokeInterop(interopEntry);assert.equal(result.text,'1:none:EOF\n');

  interopEntry=resetInterop('#include <stdio.h>\n#include "answer.h"\nint main(void){FILE *f=fopen("ran-main","w");fputs("ran",f);fclose(f);printf("%d\\n",ANSWER);return 0;}',
    'c',{'include/answer.h':'#define ANSWER 42','unselected.c':'#error must not compile this file'});
  result=await invokeInterop(interopEntry,{action:'compile'});
  assert.equal(result.exitCode,0);assert.equal(result.text,'');assert.equal(fs.existsSync(path.join(project,'ran-main')),false);
  assert.deepEqual([...result.artifact.slice(0,8)],[0,97,115,109,1,0,0,0]);
  const independentArtifact=Buffer.from(result.artifact);
  const retained=path.join(base,'grant-owned');fs.mkdirSync(retained);
  fs.writeFileSync(path.join(retained,'program.wasm'),independentArtifact);
  fs.unlinkSync(interopEntry);verifyCleanup();
  assert.deepEqual(fs.readFileSync(path.join(retained,'program.wasm')),independentArtifact);
  interopEntry=resetInterop('#include <iostream>\n#include <stdexcept>\nint main(){try{throw std::runtime_error("interop C++");}catch(const std::exception&e){std::cout<<e.what()<<"\\n";}}','cpp');
  result=await invokeInterop(interopEntry);assert.equal(result.exitCode,0);assert.equal(result.text,'interop C++\n');
  assert.deepEqual(fs.readFileSync(path.join(retained,'program.wasm')),independentArtifact);
  console.log('PASS: actual source-only single-entry interop C/C++, compile never invokes main, retained WASI bytes survive scratch/source removal, exact finite stdin/argv');

  const validation=interopHandle();
  for(const invalid of [
    {options:{unexpected:true}},{sources:[interopEntry]},{stdinPresent:false,stdin:Uint8Array.from([88])},
    {action:'compile',stdinPresent:true},{argv:Array(65).fill('x')},{argv:['x'.repeat(4097)]},
    {argv:Array(5).fill('x'.repeat(4096))},{timeoutMs:0},{timeoutMs:120001},{timeoutMs:1.5},
    {entryFile:outside},{stdinPresent:true,stdin:Uint8Array.from([0])},
    {stdinPresent:true,stdin:Uint8Array.from([0xc0,0xaf])},
    {stdinPresent:true,stdin:new Uint8Array(4097)},
  ]) assert.throws(()=>native.startInterop(validation.handle,interopRequest(interopEntry,invalid)),e=>e.code==='QFLI_INTEROP_INVALID');
  assert.deepEqual(await native.stopAndRelease(validation.handle),{runtimeStopped:true,resourcesReleased:true});
  assert.throws(()=>native.startInterop(validation.handle,interopRequest(interopEntry)),e=>e.code==='QFLI_INTEROP_INVALID');
  const reentrant=interopHandle();
  const nested=interopRequest(interopEntry);
  Object.defineProperty(nested,'action',{enumerable:true,get(){native.cancel(reentrant.handle);return 'compile';}});
  assert.throws(()=>native.startInterop(reentrant.handle,nested),e=>e.code==='QFLI_INTEROP_INVALID');
  assert.deepEqual(await native.stopAndRelease(reentrant.handle),{runtimeStopped:true,resourcesReleased:true});
  verifyCleanup();
  for(const source of ['int main(void){invalid source;}','int missing(void);int main(void){return missing();}']) {
    interopEntry=resetInterop(source);result=await invokeInterop(interopEntry,{action:'compile'});
    assert.notEqual(result.exitCode,0);assert.equal(result.artifact.length,0);assert.match(result.text,/error:|undefined/);
  }

  interopEntry=resetInterop('#include <unistd.h>\nint main(void){for(int i=0;i<25000;i++){write(1,"鸿蒙😀",10);write(2,"e",1);}return 0;}');
  result=await invokeInterop(interopEntry,{},async()=>{const end=Date.now()+80;while(Date.now()<end){};});
  assert.equal(result.exitCode,0);assert.equal(result.outputTruncated,true);
  assert.ok(result.text.length>0);assert.equal(result.text.includes('\ufffd'),false);
  interopEntry=resetInterop('#include <unistd.h>\nint main(void){char c=0xff;write(1,&c,1);return 0;}');
  result=await invokeInterop(interopEntry);assert.equal(result.exitCode,0);assert.equal(result.text,'\ufffd');
  console.log('PASS: bounded shared UTF-8 stdout/stderr retention with concurrent flood drain and delayed JS consumption');

  interopEntry=resetInterop('#include <stdio.h>\nint main(void){FILE*f=fopen("started","w");fclose(f);for(;;){}}');
  result=await invokeInterop(interopEntry,{timeoutMs:3000},async()=>{await awaitGuest();});
  assert.equal(result.exitCode,124);assert.equal(result.artifact.length,0);
  fs.unlinkSync(path.join(project,'started'));
  result=await invokeInterop(interopEntry,{},async({handle})=>{await awaitGuest();const stop=native.stopAndRelease(handle);assert.equal(native.stopAndRelease(handle),stop);await stop;});
  assert.equal(result.exitCode,130);assert.equal(result.artifact.length,0);
  interopEntry=resetInterop('#include <stdio.h>\n#include <unistd.h>\nint main(void){FILE*f=fopen("started","w");fclose(f);for(;;){write(1,"flood",5);write(2,"error",5);}}');
  result=await invokeInterop(interopEntry,{},async({handle})=>{await awaitGuest();await delay(100);await native.stopAndRelease(handle);});
  assert.equal(result.exitCode,130);assert.equal(result.artifact.length,0);assert.equal(result.outputTruncated,true);
  interopEntry=resetInterop('#include <stdio.h>\n#include <unistd.h>\nint main(void){FILE*f=fopen("started","w");fclose(f);sleep(30);}');
  result=await invokeInterop(interopEntry,{},async({handle})=>{await awaitGuest();await native.stopAndRelease(handle);});
  assert.equal(result.exitCode,130);
  interopEntry=resetInterop(hugeSource);
  result=await invokeInterop(interopEntry,{action:'compile'},async({handle})=>{await delay(30);native.cancel(handle);});
  assert.equal(result.exitCode,130);assert.equal(result.artifact.length,0);
  interopEntry=resetInterop('int main(void){return 0;}');
  result=await invokeInterop(interopEntry,{action:'compile'},async({handle})=>{native.cancel(handle);});
  assert.equal(result.exitCode,130);assert.equal(result.artifact.length,0);
  // A completed native byte export cannot bypass the original deadline merely
  // because the JS event loop did not deliver its Promise callback in time.
  result=await invokeInterop(interopEntry,{action:'compile',timeoutMs:1000},async()=>{
    const end=Date.now()+1300;while(Date.now()<end){}
  });
  assert.equal(result.exitCode,124);assert.equal(result.artifact.length,0);
  const preStopped=interopHandle();
  assert.deepEqual(await native.stopAndRelease(preStopped.handle),{runtimeStopped:true,resourcesReleased:true});
  assert.throws(()=>native.startInterop(preStopped.handle,interopRequest(interopEntry)),e=>e.code==='QFLI_INTEROP_INVALID');
  verifyCleanup();

  async function foreignReservation(worker=false) {
    const code=worker ? `const {parentPort,workerData}=require('node:worker_threads');const n=require(workerData.addon);const l=n.reserveBackend(workerData.cache);parentPort.postMessage(l===null);if(l)n.releaseBackend(l);` :
      `const n=require(process.argv[1]);const l=n.reserveBackend(process.argv[2]);process.stdout.write(l===null?'busy':'free');if(l)n.releaseBackend(l);`;
    if(!worker) return (await execFile(process.execPath,['-e',code,process.argv[2],cache])).stdout==='busy';
    return await new Promise((resolve,reject)=>{
      const w=new Worker(code,{eval:true,workerData:{addon:process.argv[2],cache}});
      w.once('message',resolve);w.once('error',reject);w.once('exit',code=>{if(code!==0)reject(Error(`worker ${code}`));});
    });
  }
  const reserved=native.reserveBackend(cache);assert.ok(reserved);
  assert.equal(native.reserveBackend(cache),null);assert.equal(await foreignReservation(),true);assert.equal(await foreignReservation(true),true);
  assert.throws(()=>native.createInterop({toolchainRoot:base,backendLease:reserved}),/missing readable/);
  assert.equal(native.releaseBackend(reserved),true);
  const successor=native.reserveBackend(cache);assert.ok(successor);assert.equal(native.releaseBackend(reserved),true);
  assert.equal(native.reserveBackend(cache),null,'stale release cannot unlock successor');assert.equal(native.releaseBackend(successor),true);
  const otherCache=path.join(base,'other-cache');fs.mkdirSync(otherCache);
  const mismatch=interopHandle();
  assert.throws(()=>native.startInterop(mismatch.handle,interopRequest(interopEntry,{cacheDirectory:otherCache})),e=>e.code==='QFLI_INTEROP_BUSY');
  assert.deepEqual(await native.stopAndRelease(mismatch.handle),{runtimeStopped:true,resourcesReleased:true});
  const editorLease=native.reserveBackend(cache);assert.ok(editorLease);
  const explicitEditor=native.create({...options(()=>{}),backendLease:editorLease});
  assert.equal(native.run(explicitEditor,project,interopEntry,[interopEntry],otherCache),false);
  assert.equal(native.releaseBackend(editorLease),true);native.destroy(explicitEditor);

  interopEntry=resetInterop('#include <unistd.h>\nint main(void){sleep(2);return 0;}');
  const blocked=interopHandle();
  assert.throws(()=>native.createInterop({toolchainRoot:sdk,backendLease:blocked.lease}),/unconsumed/);
  const blockedEntry=interopEntry;
  const running=native.startInterop(blocked.handle,interopRequest(blockedEntry,{timeoutMs:15000}));
  const editor=native.create(options(()=>{}));
  assert.equal(native.run(editor,project,blockedEntry,[blockedEntry],cache),false);
  assert.equal(native.analyze(editor,project,blockedEntry,false,[{path:blockedEntry,text:'int main(void){return 0;}'}],cache),false);
  assert.equal(native.terminal(editor,project,project,'clang',['--version'],cache),false);
  assert.equal(await foreignReservation(),true);
  native.cancel(blocked.handle);
  const blockedOutcome=await running;assert.equal(blockedOutcome.exitCode,130);
  assert.deepEqual(await native.stopAndRelease(blocked.handle),{runtimeStopped:true,resourcesReleased:true});native.destroy(editor);
  // Reverse direction: ordinary editor compiler owns the same backend until exit.
  interopEntry=resetInterop('#include <unistd.h>\nint main(void){sleep(30);}');
  const editorDone=new Promise((resolve,reject)=>{
    const h=native.create(options(e=>{if(e.kind==='exit'){native.destroy(h);resolve(e.exitCode);}}));
    assert.equal(native.run(h,project,interopEntry,[interopEntry],cache),true);
    assert.equal(native.reserveBackend(cache),null);setTimeout(()=>native.cancel(h),200);
    setTimeout(()=>reject(Error('editor exclusion timeout')),15000).unref();
  });
  assert.equal(await editorDone,130);verifyCleanup();assert.equal(await foreignReservation(),false);
  console.log('PASS: real directory-FD/process owner arbitration across editor run/analyze/terminal, worker runtimes and child processes, cache identity and stale/single-use leases');

  // Run as an ordinary UID so unlink permissions produce an actual cleanup
  // failure instead of a synthetic success/exit inference (host tests may be root).
  const cleanupScript=path.join(base,'cleanup-failure.cjs');
  fs.writeFileSync(cleanupScript,String.raw`
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const n=require(process.argv[2]),base=process.argv[3],sdk=process.argv[4];
(async()=>{
 const project=path.join(base,'project'),cache=path.join(base,'cache');fs.mkdirSync(project);fs.mkdirSync(cache);
 const entry=path.join(project,'main.c');fs.writeFileSync(entry,'#include <stdio.h>\n#include <unistd.h>\nint main(void){FILE*f=fopen("started","w");fclose(f);sleep(1);return 0;}');
 const lease=n.reserveBackend(cache),handle=n.createInterop({toolchainRoot:sdk,backendLease:lease});
 const pending=n.startInterop(handle,{action:'run',projectPath:project,entryFile:entry,cacheDirectory:cache,stdinPresent:false,stdin:new Uint8Array(),argv:[],timeoutMs:15000});
 const waitDeadline=Date.now()+10000;
 while(!fs.existsSync(path.join(project,'started'))){assert.ok(Date.now()<waitDeadline,'real guest must start');await new Promise(r=>setTimeout(r,5));}
 fs.chmodSync(cache,0o500);
 const out=await pending;assert.notEqual(out.exitCode,0);assert.equal(out.artifact.length,0);
 assert.deepEqual(await n.stopAndRelease(handle),{runtimeStopped:true,resourcesReleased:false});
 assert.equal(n.releaseBackend(lease),false);assert.equal(n.reserveBackend(cache),null);
 fs.chmodSync(cache,0o700);
 assert.deepEqual(await n.stopAndRelease(handle),{runtimeStopped:true,resourcesReleased:true});
 assert.deepEqual(fs.readdirSync(cache),[]);const next=n.reserveBackend(cache);assert.ok(next);assert.equal(n.releaseBackend(next),true);
 console.log('PASS: actual scratch deletion failure retains native ownership until checked cleanup retry');
})().catch(e=>{console.error(e);process.exit(1)});
`);
  const cleanupBase=path.join(base,'cleanup-owned');fs.mkdirSync(cleanupBase);
  const launch={};
  if(process.getuid && process.getuid()===0) {
    fs.chmodSync(base,0o755);fs.chmodSync(cleanupScript,0o644);fs.chmodSync(process.argv[2],0o755);
    fs.chownSync(cleanupBase,65534,65534);launch.uid=65534;launch.gid=65534;
  }
  const cleanup=await execFile(process.execPath,[cleanupScript,process.argv[2],cleanupBase,sdk],{...launch,timeout:25000});
  assert.equal(cleanup.stderr,'');process.stdout.write(cleanup.stdout);
  verifyCleanup(); console.log(`PASS: ${serial} legacy runs plus actual interop compilation/runtime/cleanup gates; no editor event-path replacement`);
})().catch(error => { console.error(error); process.exit(1); });
''')
    completed = subprocess.run([node, '--expose-gc', str(script), str(addon), str(work), str(resources),
                                str(root / 'test/fixtures/portable_wasm')],
                               capture_output=True, text=True, timeout=300,
                               env={**os.environ, 'UV_THREADPOOL_SIZE': '1'})
    print(completed.stdout, end='', flush=True)
    assert completed.returncode == 0, completed.stderr
    assert not completed.stderr, f'Process stderr escaped the event pipe: {completed.stderr}'
