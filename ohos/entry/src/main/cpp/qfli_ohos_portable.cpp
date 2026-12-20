// OHOS C/C++: signed in-process Clang -> WASI data -> signed interpreter.
// No subprocesses, generated native code, JIT, or process-wide stdio changes.
#include "napi/native_api.h"
#include "../../../../../native/compiler/include/qfli_compiler.h"
#include "../../../../../native/compiler/include/qfli_code_analysis.h"
#include "../../../../../native/portable/include/qfli_wasm.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cmath>
#include <cctype>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <memory>
#include <mutex>
#include <new>
#include <set>
#include <string>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>
#include <dirent.h>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
std::string Join(const std::string &base, const std::string &part) {
    return base + (base.empty() || base.back() != '/' ? "/" : "") + part;
}

bool ResolvePath(const std::string &path, std::string *resolved) {
    if (path.empty() || path.front() != '/' || path.find('\0') != std::string::npos) return false;
    char *canonical = realpath(path.c_str(), nullptr);
    if (canonical == nullptr) return false;
    resolved->assign(canonical);
    free(canonical);
    return true;
}

bool IsRegular(const std::string &path) {
    struct stat info;
    return stat(path.c_str(), &info) == 0 && S_ISREG(info.st_mode) && access(path.c_str(), R_OK) == 0;
}

bool IsSource(const std::string &path) {
    const size_t dot = path.find_last_of('.');
    if (dot == std::string::npos) return false;
    std::string extension = path.substr(dot);
    for (char &character : extension) character = static_cast<char>(tolower(static_cast<unsigned char>(character)));
    return extension == ".c" || extension == ".cpp" || extension == ".cc" || extension == ".cxx";
}

bool ValidateSources(std::string *project, std::string *entry, std::vector<std::string> *sources) {
    struct stat info;
    if (!ResolvePath(*project, project) || stat(project->c_str(), &info) != 0 ||
        !S_ISDIR(info.st_mode) || access(project->c_str(), R_OK | X_OK) != 0 ||
        !ResolvePath(*entry, entry) || !IsSource(*entry) || sources->empty()) return false;
    const std::string prefix = Join(*project, "");
    bool includesEntry = false;
    std::set<std::string> unique;
    for (std::string &source : *sources) {
        if (!ResolvePath(source, &source) || !IsSource(source) ||
            source.compare(0, prefix.size(), prefix) != 0 || !IsRegular(source) ||
            !unique.insert(source).second) return false;
        includesEntry = includesEntry || source == *entry;
    }
    return includesEntry;
}

// Do not follow program-created symlinks. Report errors for interop cleanup fences.
bool RemoveTreeAt(int parent, const char *name) {
    const int descriptor = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (descriptor < 0) {
        if (errno == ENOENT) return true;
        if (errno != ENOTDIR && errno != ELOOP) return false;
        return unlinkat(parent, name, 0) == 0 || errno == ENOENT;
    }
    DIR *directory = fdopendir(descriptor);
    if (directory == nullptr) { close(descriptor); return false; }
    bool removed = true;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(directory);
        if (entry == nullptr) { if (errno != 0) removed = false; break; }
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        if (!RemoveTreeAt(dirfd(directory), entry->d_name)) removed = false;
    }
    if (closedir(directory) != 0) removed = false;
    if (unlinkat(parent, name, AT_REMOVEDIR) != 0 && errno != ENOENT) removed = false;
    return removed;
}

struct OwnedFd {
    int value = -1;
    bool *closeStatus = nullptr;
    OwnedFd() = default;
    explicit OwnedFd(int descriptor, bool *status = nullptr) : value(descriptor), closeStatus(status) {}
    OwnedFd(const OwnedFd &) = delete;
    OwnedFd &operator=(const OwnedFd &) = delete;
    ~OwnedFd() { Reset(); }
    bool Reset(int descriptor = -1) {
        const bool closed = value < 0 || close(value) == 0;
        if (!closed && closeStatus != nullptr) *closeStatus = false;
        value = descriptor;
        return closed;
    }
};

// Native ownership is shared by Ability runtimes; flock also excludes another
// process using the same application cache directory. No lock file is created.
struct BackendReservation {
    OwnedFd directory;
    dev_t device = 0;
    ino_t inode = 0;
    bool bound = false;
    bool launched = false;
    bool released = false;
};
std::mutex backendMutex;
std::shared_ptr<BackendReservation> backendOwner;

std::shared_ptr<BackendReservation> ReserveDirectory(const std::string &cache) {
    std::string canonical;
    if (!ResolvePath(cache, &canonical)) return nullptr;
    OwnedFd directory(open(canonical.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    struct stat info;
    if (directory.value < 0 || fstat(directory.value, &info) != 0 ||
        !S_ISDIR(info.st_mode) || access(canonical.c_str(), W_OK | X_OK) != 0) return nullptr;
    std::lock_guard<std::mutex> lock(backendMutex);
    if (backendOwner != nullptr || flock(directory.value, LOCK_EX | LOCK_NB) != 0) return nullptr;
    auto reservation = std::make_shared<BackendReservation>();
    reservation->device = info.st_dev;
    reservation->inode = info.st_ino;
    reservation->directory.value = directory.value;
    directory.value = -1;
    backendOwner = reservation;
    return reservation;
}

bool ReleaseReservation(const std::shared_ptr<BackendReservation> &reservation, bool afterCleanup = false) {
    if (reservation == nullptr) return false;
    std::lock_guard<std::mutex> lock(backendMutex);
    if (reservation->released) return true;
    if (backendOwner != reservation || (reservation->launched && !afterCleanup)) return false;
    if (reservation->directory.value < 0) return false;
    // Closing the owned open-file description releases flock. Never unlock it
    // ahead of cleanup/close, and never operate on a successor's description.
    if (!reservation->directory.Reset()) {
        // A close failure is not a successful release receipt. Keep local
        // ownership fail-closed rather than granting a successor operation.
        return false;
    }
    reservation->released = true;
    backendOwner.reset();
    return true;
}

struct OpaqueHandle {
    const uint64_t kind;
    explicit OpaqueHandle(uint64_t value) : kind(value) {}
};
constexpr uint64_t RUN_HANDLE_KIND = 0x71666c6972756e31ULL;
constexpr uint64_t LEASE_HANDLE_KIND = 0x71666c696c736531ULL;
struct BackendLeaseHandle : OpaqueHandle {
    std::shared_ptr<BackendReservation> reservation;
    BackendLeaseHandle() : OpaqueHandle(LEASE_HANDLE_KIND) {}
};

struct Pipe {
    OwnedFd reader;
    OwnedFd writer;
    explicit Pipe(bool *closeStatus = nullptr) {
        reader.closeStatus = closeStatus;
        writer.closeStatus = closeStatus;
        int descriptors[2];
        if (pipe2(descriptors, O_CLOEXEC) != 0) throw std::system_error(errno, std::generic_category(), "Cannot create output pipe");
        reader.value = descriptors[0];
        writer.value = descriptors[1];
    }
};

struct RunState {
    enum class Mode { Project, Compiler, Program };
    napi_threadsafe_function events = nullptr;
    std::string sdkRoot;
    std::string project;
    std::string entry;
    std::vector<std::string> sources;
    bool analyzing = false;
    bool analysisCpp = false;
    std::vector<std::string> analysisText;
    Mode mode = Mode::Project;
    std::string workingDirectory;
    std::string command;
    std::vector<std::string> arguments;
    std::string cache;
    bool accepted = false; // JS-thread owned; never reopened after acceptance.
    bool configuring = false; // Reject reentrant start during JS property reads.
    bool interop = false;
    bool compileOnly = false;
    bool stdinPresent = false;
    std::vector<uint8_t> stdinBytes;
    std::shared_ptr<BackendReservation> reservation;
    std::chrono::steady_clock::time_point deadline;
    // 0 = running, 1 = cancellation, 2 = deadline. First stop wins.
    std::atomic<int> stopCause{0};
    std::atomic<bool> cancelled{false};
    std::mutex lifecycleMutex;
    std::condition_variable lifecycleChanged;
    std::mutex cleanupMutex;
    bool workerFinished = false;
    bool completionDelivered = false; // JS-thread owned.
    bool watchdogDone = false;
    bool runtimeStopped = false;
    bool resourcesReleased = false;
    bool descriptorsClosed = true;
    std::string scratch;
    dev_t scratchDevice = 0;
    ino_t scratchInode = 0;
    int exitCode = 127;
    std::vector<uint8_t> artifact;
    std::mutex outputMutex;
    std::string retainedText;
    bool outputTruncated = false;
    std::mutex sessionMutex;
    qfli_compiler_session *compiler = nullptr;
    qfli_wasm_session *runtime = nullptr;
    std::string pending[2]; // One reader owns each stream, then the joined worker.
    ~RunState() {
        if (events != nullptr) napi_release_threadsafe_function(events, napi_tsfn_release);
    }
};

struct RunHandle : OpaqueHandle {
    std::shared_ptr<RunState> state;
    napi_ref stopPromise = nullptr;
    RunHandle() : OpaqueHandle(RUN_HANDLE_KIND) {}
};

void RequestCancel(RunState *state) {
    if (state == nullptr) return;
    int expected = 0;
    state->stopCause.compare_exchange_strong(expected, 1);
    state->cancelled.store(true);
    std::lock_guard<std::mutex> lock(state->sessionMutex);
    qfli_compiler_cancel(state->compiler);
    qfli_wasm_cancel(state->runtime);
}

bool Stopped(RunState *state) {
    if (state->interop && std::chrono::steady_clock::now() >= state->deadline) {
        int expected = 0;
        state->stopCause.compare_exchange_strong(expected, 2);
        RequestCancel(state);
    }
    return state->cancelled.load();
}

int StoppedCode(RunState *state) {
    return state->interop && state->stopCause.load() == 2 ? 124 : 130;
}

bool BindReservation(RunState *state, const std::shared_ptr<BackendReservation> &reservation) {
    std::lock_guard<std::mutex> lock(backendMutex);
    if (reservation == nullptr || backendOwner != reservation || reservation->released || reservation->bound) return false;
    reservation->bound = true;
    state->reservation = reservation;
    return true;
}

void UnbindFailedCreate(RunState *state) {
    std::lock_guard<std::mutex> lock(backendMutex);
    if (state->reservation != nullptr && !state->reservation->launched && !state->reservation->released) {
        state->reservation->bound = false;
    }
}

bool CacheIdentity(const std::shared_ptr<BackendReservation> &reservation, const std::string &cache) {
    if (reservation == nullptr) return false;
    std::string canonical;
    if (!ResolvePath(cache, &canonical)) return false;
    OwnedFd directory(open(canonical.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    struct stat info;
    const bool matches = directory.value >= 0 && fstat(directory.value, &info) == 0 &&
        info.st_dev == reservation->device && info.st_ino == reservation->inode;
    return directory.Reset() && matches;
}

bool ClaimBackend(RunState *state) {
    if (state->reservation == nullptr) {
        auto reservation = ReserveDirectory(state->cache);
        if (reservation == nullptr || !BindReservation(state, reservation)) return false;
    }
    if (!CacheIdentity(state->reservation, state->cache)) return false;
    std::lock_guard<std::mutex> lock(backendMutex);
    auto reservation = state->reservation;
    if (backendOwner != reservation || reservation->released || !reservation->bound || reservation->launched) return false;
    reservation->launched = true;
    return true;
}

void DestroySessions(RunState *state) {
    // Both API calls have returned. Holding the lock excludes concurrent cancel.
    std::lock_guard<std::mutex> lock(state->sessionMutex);
    qfli_compiler_destroy(state->compiler);
    state->compiler = nullptr;
    qfli_wasm_destroy(state->runtime);
    state->runtime = nullptr;
}

struct EventPayload {
    bool isExit = false;
    bool isError = false;
    int exitCode = 0;
    std::string text;
};

void CallJsEvent(napi_env env, napi_value callback, void *, void *data) {
    std::unique_ptr<EventPayload> payload(static_cast<EventPayload *>(data));
    if (env == nullptr || callback == nullptr) return;
    napi_value event = nullptr, kind = nullptr, value = nullptr, receiver = nullptr;
    if (napi_create_object(env, &event) != napi_ok) return;
    const char *kindText = payload->isExit ? "exit" : (payload->isError ? "stderr" : "stdout");
    if (napi_create_string_utf8(env, kindText, NAPI_AUTO_LENGTH, &kind) != napi_ok ||
        napi_set_named_property(env, event, "kind", kind) != napi_ok) return;
    if (payload->isExit) {
        if (napi_create_int32(env, payload->exitCode, &value) != napi_ok ||
            napi_set_named_property(env, event, "exitCode", value) != napi_ok) return;
    } else {
        if (napi_create_string_utf8(env, payload->text.data(), payload->text.size(), &value) != napi_ok ||
            napi_set_named_property(env, event, "text", value) != napi_ok) return;
    }
    if (napi_get_undefined(env, &receiver) == napi_ok) napi_call_function(env, receiver, callback, 1, &event, nullptr);
}

void EmitEvent(RunState *state, std::unique_ptr<EventPayload> payload) {
    if (state->events != nullptr &&
        napi_call_threadsafe_function(state->events, payload.get(), napi_tsfn_nonblocking) == napi_ok) {
        payload.release();
    } else {
        RequestCancel(state);
    }
}

size_t CompleteUtf8Length(const std::string &text) {
    if (text.empty()) return 0;
    size_t start = text.size() - 1;
    while (start > 0 && (static_cast<unsigned char>(text[start]) & 0xc0) == 0x80) --start;
    const unsigned char lead = static_cast<unsigned char>(text[start]);
    const size_t expected = lead >= 0xc2 && lead <= 0xdf ? 2 :
        (lead >= 0xe0 && lead <= 0xef ? 3 : (lead >= 0xf0 && lead <= 0xf4 ? 4 : 1));
    return text.size() - start < expected ? start : text.size();
}

void RetainInteropText(RunState *state, const char *text, size_t length) {
    std::lock_guard<std::mutex> lock(state->outputMutex);
    if (state->outputTruncated || state->retainedText.size() + length > 4096) {
        state->outputTruncated = true;
        return;
    }
    state->retainedText.append(text, length);
}

// Each reader owns its incremental decoder. Only the shared retained prefix is
// locked; discarded output continues draining without queuing JS callbacks.
void InteropOutput(RunState *state, bool error, const char *text, size_t length, bool final = false) {
    std::string &pending = state->pending[error ? 1 : 0];
    pending.append(text, length);
    {
        std::lock_guard<std::mutex> lock(state->outputMutex);
        if (state->outputTruncated) { pending.clear(); return; }
    }
    size_t offset = 0;
    while (offset < pending.size()) {
        const auto lead = static_cast<unsigned char>(pending[offset]);
        size_t width = lead < 0x80 ? 1 : lead >= 0xc2 && lead <= 0xdf ? 2 :
            lead >= 0xe0 && lead <= 0xef ? 3 : lead >= 0xf0 && lead <= 0xf4 ? 4 : 0;
        bool valid = width != 0;
        for (size_t index = 1; valid && index < width && offset + index < pending.size(); ++index) {
            const auto next = static_cast<unsigned char>(pending[offset + index]);
            valid = (next & 0xc0) == 0x80 && !(index == 1 &&
                ((lead == 0xe0 && next < 0xa0) || (lead == 0xed && next >= 0xa0) ||
                 (lead == 0xf0 && next < 0x90) || (lead == 0xf4 && next >= 0x90)));
        }
        if (valid && offset + width > pending.size() && !final) break;
        if (!valid || offset + width > pending.size()) {
            RetainInteropText(state, "\xef\xbf\xbd", 3);
            ++offset;
        } else {
            RetainInteropText(state, pending.data() + offset, width);
            offset += width;
        }
    }
    pending.erase(0, offset);
}

void OnOutput(RunState *state, bool error, const char *text, size_t length) {
    if (state->interop) { InteropOutput(state, error, text, length); return; }
    std::string &pending = state->pending[error ? 1 : 0];
    pending.append(text, length);
    const size_t complete = CompleteUtf8Length(pending);
    if (complete == 0) return;
    auto payload = std::make_unique<EventPayload>();
    payload->isError = error;
    payload->text.assign(pending, 0, complete);
    pending.erase(0, complete);
    EmitEvent(state, std::move(payload));
}

void DrainPipe(RunState *state, int descriptor, bool error) noexcept {
    bool discard = false;
    char buffer[8192];
    for (;;) {
        const ssize_t length = read(descriptor, buffer, sizeof(buffer));
        if (length < 0 && errno == EINTR) continue;
        if (length <= 0) {
            if (length < 0) RequestCancel(state);
            return;
        }
        if (discard) continue;
        try {
            OnOutput(state, error, buffer, static_cast<size_t>(length));
        } catch (...) {
            // Continue draining until the compiler/interpreter joins, so a
            // failed consumer cannot deadlock a writer or trigger SIGPIPE.
            discard = true;
            RequestCancel(state);
        }
    }
}

void WriteDiagnostic(int descriptor, const std::string &message) {
    size_t offset = 0;
    while (offset < message.size()) {
        const ssize_t count = write(descriptor, message.data() + offset, message.size() - offset);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return;
        offset += static_cast<size_t>(count);
    }
}

void ReportFailure(RunState *state, int descriptor, bool readerStarted, const char *message) noexcept {
    try {
        if (readerStarted) {
            WriteDiagnostic(descriptor, std::string("Forge: ") + message + "\n");
        } else {
            OnOutput(state, true, message, strlen(message));
            OnOutput(state, true, "\n", 1);
        }
    } catch (...) {
        RequestCancel(state);
    }
}

void PrepareInteropInput(RunState *state, const std::string &directory, OwnedFd *input) {
    // Snapshot both explicit and fallback input before guest execution. The
    // guest can write its project input.txt, but cannot extend this private EOF.
    const std::string path = Join(directory, "stdin.bin");
    OwnedFd writer(open(path.c_str(), O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW | O_CLOEXEC, 0600),
        &state->descriptorsClosed);
    if (writer.value < 0) throw std::system_error(errno, std::generic_category(), "Cannot create finite input");
    if (state->stdinPresent) {
        size_t offset = 0;
        while (offset < state->stdinBytes.size()) {
            if (Stopped(state)) return;
            const ssize_t count = write(writer.value, state->stdinBytes.data() + offset, state->stdinBytes.size() - offset);
            if (count < 0 && errno == EINTR) continue;
            if (count <= 0) throw std::system_error(errno, std::generic_category(), "Cannot write finite input");
            offset += static_cast<size_t>(count);
        }
    } else {
        OwnedFd source(open(Join(state->project, "input.txt").c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK),
            &state->descriptorsClosed);
        const bool missing = source.value < 0 && errno == ENOENT;
        struct stat before;
        if (!missing) {
            if (source.value < 0 || fstat(source.value, &before) != 0 || !S_ISREG(before.st_mode) ||
                before.st_size < 0 || before.st_size > 262144) throw std::runtime_error("Invalid finite project input.txt");
            char bytes[8192];
            size_t total = 0;
            for (;;) {
                if (Stopped(state)) return;
                const ssize_t count = read(source.value, bytes, sizeof(bytes));
                if (count < 0 && errno == EINTR) continue;
                if (count < 0) throw std::system_error(errno, std::generic_category(), "Cannot read project input.txt");
                if (count == 0) break;
                total += static_cast<size_t>(count);
                if (total > 262144) throw std::runtime_error("Project input.txt exceeds finite input bound");
                size_t offset = 0;
                while (offset < static_cast<size_t>(count)) {
                    const ssize_t written = write(writer.value, bytes + offset, static_cast<size_t>(count) - offset);
                    if (written < 0 && errno == EINTR) continue;
                    if (written <= 0) throw std::system_error(errno, std::generic_category(), "Cannot snapshot finite input");
                    offset += static_cast<size_t>(written);
                }
            }
            struct stat after;
            if (fstat(source.value, &after) != 0 || before.st_dev != after.st_dev || before.st_ino != after.st_ino ||
                before.st_size != after.st_size || total != static_cast<size_t>(before.st_size)) {
                throw std::runtime_error("Project input.txt changed during finite input capture");
            }
        }
        if (!source.Reset()) throw std::runtime_error("Cannot close project finite input");
    }
    if (!writer.Reset()) throw std::runtime_error("Cannot close finite input");
    input->Reset(open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC));
    struct stat info;
    if (input->value < 0 || fstat(input->value, &info) != 0 || !S_ISREG(info.st_mode)) {
        throw std::runtime_error("Interop input must be a readable regular file");
    }
}

void ExportInteropModule(RunState *state, const std::string &directory) {
    if (Stopped(state)) return;
    const size_t slash = directory.find_last_of('/');
    OwnedFd build(openat(state->reservation->directory.value, directory.c_str() + slash + 1,
        O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW), &state->descriptorsClosed);
    struct stat buildInfo;
    if (build.value < 0 || fstat(build.value, &buildInfo) != 0 || buildInfo.st_dev != state->scratchDevice ||
        buildInfo.st_ino != state->scratchInode) throw std::runtime_error("Compiled artifact scratch identity changed");
    OwnedFd module(openat(build.value, "program.wasm", O_RDONLY | O_CLOEXEC | O_NOFOLLOW),
        &state->descriptorsClosed);
    struct stat before;
    if (module.value < 0 || fstat(module.value, &before) != 0 || !S_ISREG(before.st_mode) ||
        before.st_size < 8 || before.st_size > 33554432) throw std::runtime_error("Invalid compiled WASI artifact");
    std::vector<uint8_t> bytes(static_cast<size_t>(before.st_size));
    size_t offset = 0;
    while (offset < bytes.size()) {
        if (Stopped(state)) return;
        const ssize_t count = read(module.value, bytes.data() + offset, std::min<size_t>(65536, bytes.size() - offset));
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) throw std::runtime_error("Incomplete compiled WASI artifact");
        offset += static_cast<size_t>(count);
    }
    uint8_t extra;
    struct stat after;
    if (read(module.value, &extra, 1) != 0 || fstat(module.value, &after) != 0 ||
        before.st_dev != after.st_dev || before.st_ino != after.st_ino || before.st_size != after.st_size ||
        memcmp(bytes.data(), "\0asm\1\0\0\0", 8) != 0) throw std::runtime_error("Changed compiled WASI artifact");
    if (!module.Reset() || !build.Reset()) throw std::runtime_error("Cannot close compiled WASI artifact");
    if (!Stopped(state)) state->artifact = std::move(bytes);
}

int Execute(RunState *state, const std::string &directory) {
    if (Stopped(state)) return StoppedCode(state);
    Pipe output(&state->descriptorsClosed), errors(&state->descriptorsClosed);
    std::thread outputReader, errorReader;
    OwnedFd input(-1, &state->descriptorsClosed);
    int code = 127;
    try {
        outputReader = std::thread(DrainPipe, state, output.reader.value, false);
        errorReader = std::thread(DrainPipe, state, errors.reader.value, true);
        if (!Stopped(state) && state->mode != RunState::Mode::Program) {
            std::lock_guard<std::mutex> lock(state->sessionMutex);
            state->compiler = qfli_compiler_create();
            qfli_compiler_set_threads(state->compiler, 1);
            if (state->cancelled.load()) qfli_compiler_cancel(state->compiler);
        }
        if (state->compiler != nullptr && state->analyzing) {
            std::vector<qfli_source_snapshot> snapshots;
            for (size_t index = 0; index < state->sources.size(); ++index) {
                snapshots.push_back({state->sources[index].c_str(),
                    state->analysisText[index].data(), state->analysisText[index].size()});
            }
            code = qfli_compiler_analyze(state->compiler, state->sdkRoot.c_str(),
                state->project.c_str(), state->entry.c_str(), state->analysisCpp,
                snapshots.data(), snapshots.size(), output.writer.value, errors.writer.value);
        } else if (state->mode == RunState::Mode::Program) {
            code = 0;
        } else if (state->compiler != nullptr && state->mode == RunState::Mode::Compiler) {
            std::vector<const char *> arguments;
            for (const std::string &argument : state->arguments) arguments.push_back(argument.c_str());
            code = qfli_compiler_command(state->compiler, state->sdkRoot.c_str(), state->project.c_str(),
                state->workingDirectory.c_str(), directory.c_str(), state->command.c_str(),
                arguments.data(), arguments.size(), output.writer.value, errors.writer.value);
        } else if (state->compiler != nullptr) {
            std::vector<const char *> sources;
            for (const std::string &source : state->sources) sources.push_back(source.c_str());
            code = Stopped(state) ? StoppedCode(state) :
                qfli_compiler_compile(state->compiler, state->sdkRoot.c_str(), state->project.c_str(),
                    directory.c_str(), sources.data(), sources.size(), errors.writer.value);
        } else {
            WriteDiagnostic(errors.writer.value, "Forge: cannot create compiler session\n");
        }
        DestroySessions(state);
        if (state->interop && state->compileOnly && code == 0 && !Stopped(state)) ExportInteropModule(state, directory);
        if (code == 0 && !state->compileOnly && !state->analyzing && state->mode != RunState::Mode::Compiler && !Stopped(state)) {
            const std::string &workingDirectory = state->mode == RunState::Mode::Program ?
                state->workingDirectory : state->project;
            bool missingInput = false;
            if (state->interop) {
                PrepareInteropInput(state, directory, &input);
                missingInput = !state->stdinPresent;
            } else {
                input.Reset(open(Join(workingDirectory, "input.txt").c_str(), O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK));
                missingInput = input.value < 0 && errno == ENOENT;
                if (missingInput) input.Reset(open("/dev/null", O_RDONLY | O_CLOEXEC));
            }
            struct stat info;
            if (input.value < 0 || fstat(input.value, &info) != 0 ||
                (!S_ISREG(info.st_mode) && !(missingInput && S_ISCHR(info.st_mode)))) {
                WriteDiagnostic(errors.writer.value, "Forge: input.txt must be a readable regular file\n");
                code = 127;
            } else {
                {
                    std::lock_guard<std::mutex> lock(state->sessionMutex);
                    state->runtime = qfli_wasm_create();
                    if (state->cancelled.load()) qfli_wasm_cancel(state->runtime);
                }
                if (state->runtime != nullptr) {
                    const std::string module = state->mode == RunState::Mode::Program ?
                        state->entry : Join(directory, "program.wasm");
                    std::vector<const char *> arguments;
                    for (const std::string &argument : state->arguments) arguments.push_back(argument.c_str());
                    code = Stopped(state) ? StoppedCode(state) :
                        qfli_wasm_run_with_args(state->runtime, module.c_str(), workingDirectory.c_str(),
                            input.value, output.writer.value, errors.writer.value, 0,
                            arguments.data(), arguments.size());
                    const char *message = qfli_wasm_error(state->runtime);
                    if (message != nullptr && *message && !state->cancelled.load()) {
                        WriteDiagnostic(errors.writer.value, std::string("Forge: ") + message + "\n");
                    }
                } else {
                    WriteDiagnostic(errors.writer.value, "Forge: cannot create interpreter session\n");
                    code = 127;
                }
            }
        }
    } catch (const std::exception &error) {
        ReportFailure(state, errors.writer.value, errorReader.joinable(), error.what());
        code = 127;
    } catch (...) {
        ReportFailure(state, errors.writer.value, errorReader.joinable(), "Unknown compiler/interpreter error");
        code = 127;
    }
    DestroySessions(state);
    if (!input.Reset()) state->descriptorsClosed = false;
    if (!output.writer.Reset()) state->descriptorsClosed = false;
    if (!errors.writer.Reset()) state->descriptorsClosed = false;
    if (outputReader.joinable()) outputReader.join();
    if (errorReader.joinable()) errorReader.join();
    if (!output.reader.Reset()) state->descriptorsClosed = false;
    if (!errors.reader.Reset()) state->descriptorsClosed = false;
    return Stopped(state) ? StoppedCode(state) : code;
}

bool CleanupInterop(RunState *state) {
    std::lock_guard<std::mutex> lock(state->cleanupMutex);
    if (state->resourcesReleased) return true;
    if (!state->runtimeStopped || !state->descriptorsClosed) return false;
    if (!state->scratch.empty()) {
        const size_t slash = state->scratch.find_last_of('/');
        const char *name = state->scratch.c_str() + slash + 1;
        struct stat info;
        if (fstatat(state->reservation->directory.value, name, &info, AT_SYMLINK_NOFOLLOW) == 0) {
            if (!S_ISDIR(info.st_mode) || info.st_dev != state->scratchDevice || info.st_ino != state->scratchInode) return false;
        } else if (errno != ENOENT) return false;
        if (!RemoveTreeAt(state->reservation->directory.value, name)) return false;
        state->scratch.clear();
    }
    std::vector<uint8_t>().swap(state->stdinBytes);
    state->resourcesReleased = ReleaseReservation(state->reservation, true);
    return state->resourcesReleased;
}

void RunOnWorker(std::shared_ptr<RunState> state) {
    int code = 127;
    std::string directory;
    try {
        const std::string pattern = Join(state->cache, "qfli-wasi-XXXXXX");
        std::vector<char> buffer(pattern.begin(), pattern.end());
        buffer.push_back('\0');
        if (mkdtemp(buffer.data()) == nullptr) throw std::system_error(errno, std::generic_category(), "Cannot create compiler temporary directory");
        directory = buffer.data();
        code = Execute(state.get(), directory);
    } catch (const std::exception &error) {
        ReportFailure(state.get(), -1, false, error.what());
    } catch (...) {
        ReportFailure(state.get(), -1, false, "Portable runtime failed unexpectedly");
    }
    DestroySessions(state.get());
    // Legacy consumers retain their existing event protocol. Reservation release
    // precedes exit delivery so an uncontended successor behaves as before.
    const bool removed = directory.empty() || RemoveTreeAt(AT_FDCWD, directory.c_str());
    if (removed && state->descriptorsClosed) ReleaseReservation(state->reservation, true);
    try {
        for (int index = 0; index < 2; ++index) {
            if (state->pending[index].empty()) continue;
            auto tail = std::make_unique<EventPayload>();
            tail->isError = index == 1;
            tail->text.swap(state->pending[index]);
            EmitEvent(state.get(), std::move(tail));
        }
    } catch (...) {
        RequestCancel(state.get());
    }
    std::unique_ptr<EventPayload> terminal(new (std::nothrow) EventPayload());
    if (terminal) {
        terminal->isExit = true;
        terminal->exitCode = state->cancelled.load() ? 130 : code;
        EmitEvent(state.get(), std::move(terminal));
    }
    napi_release_threadsafe_function(state->events, napi_tsfn_release);
    state->events = nullptr;
}

bool ReadString(napi_env env, napi_value value, std::string *output, size_t maximum = 16 * 1024 * 1024) {
    napi_valuetype type = napi_undefined;
    if (napi_typeof(env, value, &type) != napi_ok || type != napi_string) return false;
    size_t length = 0;
    if (napi_get_value_string_utf8(env, value, nullptr, 0, &length) != napi_ok || length > maximum) return false;
    std::vector<char> buffer(length + 1);
    if (napi_get_value_string_utf8(env, value, buffer.data(), buffer.size(), &length) != napi_ok) return false;
    output->assign(buffer.data(), length);
    return output->find('\0') == std::string::npos;
}

napi_value Boolean(napi_env env, bool value) {
    napi_value result = nullptr;
    napi_get_boolean(env, value, &result);
    return result;
}

bool InitFailure(napi_env env, const std::string &message) {
    bool pending = false;
    if (napi_is_exception_pending(env, &pending) != napi_ok || !pending) {
        napi_throw_error(env, "QFLI_NATIVE_INIT", message.c_str());
    }
    return false;
}

void FinalizeHandle(napi_env env, void *data, void *) {
    auto *handle = static_cast<RunHandle *>(data);
    RequestCancel(handle->state.get());
    if (handle->state != nullptr && !handle->state->accepted) ReleaseReservation(handle->state->reservation);
    if (handle->stopPromise != nullptr) napi_delete_reference(env, handle->stopPromise);
    delete handle;
}

RunHandle *ReadRunHandle(napi_env env, napi_value value) {
    void *raw = nullptr;
    if (napi_get_value_external(env, value, &raw) != napi_ok || raw == nullptr ||
        static_cast<OpaqueHandle *>(raw)->kind != RUN_HANDLE_KIND) return nullptr;
    return static_cast<RunHandle *>(raw);
}

std::shared_ptr<RunState> ReadHandle(napi_env env, napi_value value) {
    auto *handle = ReadRunHandle(env, value);
    return handle == nullptr ? nullptr : handle->state;
}

std::shared_ptr<BackendReservation> ReadLease(napi_env env, napi_value value) {
    void *raw = nullptr;
    if (napi_get_value_external(env, value, &raw) != napi_ok || raw == nullptr ||
        static_cast<OpaqueHandle *>(raw)->kind != LEASE_HANDLE_KIND) return nullptr;
    return static_cast<BackendLeaseHandle *>(raw)->reservation;
}

void FinalizeLease(napi_env, void *data, void *) {
    auto *handle = static_cast<BackendLeaseHandle *>(data);
    // Successful binding transfers native lifetime to the handle/worker. GC of
    // the original JS lease must not release another Ability's active handle.
    bool unbound = false;
    {
        std::lock_guard<std::mutex> lock(backendMutex);
        unbound = !handle->reservation->bound;
    }
    if (unbound) ReleaseReservation(handle->reservation);
    delete handle;
}

napi_value ReserveBackend(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value argument = nullptr;
    std::string cache;
    if (napi_get_cb_info(env, info, &argc, &argument, nullptr, nullptr) != napi_ok || argc != 1 ||
        !ReadString(env, argument, &cache, 4096)) {
        InitFailure(env, "Forge: reserveBackend requires an absolute application cache directory");
        return nullptr;
    }
    auto reservation = ReserveDirectory(cache);
    if (reservation == nullptr) { napi_value result; napi_get_null(env, &result); return result; }
    auto handle = std::make_unique<BackendLeaseHandle>();
    handle->reservation = reservation;
    napi_value external = nullptr;
    if (napi_create_external(env, handle.get(), FinalizeLease, nullptr, &external) != napi_ok) {
        ReleaseReservation(reservation);
        return nullptr;
    }
    handle.release();
    return external;
}

napi_value ReleaseBackend(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value argument = nullptr;
    return Boolean(env, napi_get_cb_info(env, info, &argc, &argument, nullptr, nullptr) == napi_ok && argc == 1 &&
        ReleaseReservation(ReadLease(env, argument)));
}

bool ReadSdkRoot(napi_env env, napi_value root, RunState *state) {
    if (!ReadString(env, root, &state->sdkRoot) || !ResolvePath(state->sdkRoot, &state->sdkRoot)) {
        return InitFailure(env, "Forge: toolchainRoot must be an absolute WASI SDK path");
    }
    for (const char *relative : {
        "toolchain.json", "share/wasi-sysroot/include/wasm32-wasip1/stdio.h",
        "share/wasi-sysroot/include/wasm32-wasip1/eh/c++/v1/vector",
        "share/wasi-sysroot/lib/wasm32-wasip1/libc.a",
        "share/wasi-sysroot/lib/wasm32-wasip1/libsetjmp.a",
        "share/wasi-sysroot/lib/wasm32-wasip1/libwasi-emulated-process-clocks.a",
        "share/wasi-sysroot/lib/wasm32-wasip1/eh/libc++.a",
        "share/wasi-sysroot/lib/wasm32-wasip1/eh/libc++abi.a",
        "share/wasi-sysroot/lib/wasm32-wasip1/eh/libunwind.a",
        "share/wasi-sysroot/include/wasm32-wasip1-threads/pthread.h",
        "share/wasi-sysroot/include/wasm32-wasip1-threads/eh/c++/v1/vector",
        "share/wasi-sysroot/lib/wasm32-wasip1-threads/libc.a",
        "share/wasi-sysroot/lib/wasm32-wasip1-threads/libsetjmp.a",
        "share/wasi-sysroot/lib/wasm32-wasip1-threads/libwasi-emulated-process-clocks.a",
        "share/wasi-sysroot/lib/wasm32-wasip1-threads/eh/libc++.a",
        "share/wasi-sysroot/lib/wasm32-wasip1-threads/eh/libc++abi.a",
        "share/wasi-sysroot/lib/wasm32-wasip1-threads/eh/libunwind.a",
        "lib/clang/22/include/stddef.h",
        "lib/clang/22/lib/wasm32-unknown-wasip1/libclang_rt.builtins.a",
        "lib/clang/22/lib/wasm32-unknown-wasip1-threads/libclang_rt.builtins.a",
    }) {
        if (!IsRegular(Join(state->sdkRoot, relative))) {
            return InitFailure(env, "Forge: missing readable WASI SDK resource '" + Join(state->sdkRoot, relative) + "'");
        }
    }
    return true;
}

napi_value Create(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr}, root = nullptr, callback = nullptr;
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc != 1 ||
        napi_get_named_property(env, args[0], "toolchainRoot", &root) != napi_ok ||
        napi_get_named_property(env, args[0], "onEvent", &callback) != napi_ok) {
        InitFailure(env, "Forge: create requires toolchainRoot and onEvent");
        return nullptr;
    }
    auto state = std::make_shared<RunState>();
    napi_valuetype type = napi_undefined;
    if (napi_typeof(env, callback, &type) != napi_ok || type != napi_function) {
        InitFailure(env, "Forge: onEvent must be a function");
        return nullptr;
    }
    if (!ReadSdkRoot(env, root, state.get())) return nullptr;
    bool suppliedLease = false;
    napi_value lease = nullptr;
    if (napi_has_named_property(env, args[0], "backendLease", &suppliedLease) != napi_ok ||
        (suppliedLease && (napi_get_named_property(env, args[0], "backendLease", &lease) != napi_ok ||
            !BindReservation(state.get(), ReadLease(env, lease))))) {
        InitFailure(env, "Forge: backendLease must be an unconsumed native reservation");
        return nullptr;
    }
    napi_value name = nullptr;
    if (napi_create_string_utf8(env, "qfli_ohos_portable_events", NAPI_AUTO_LENGTH, &name) != napi_ok ||
        napi_create_threadsafe_function(env, callback, nullptr, name, 0, 1, nullptr, nullptr,
            nullptr, CallJsEvent, &state->events) != napi_ok) {
        UnbindFailedCreate(state.get());
        InitFailure(env, "Forge: cannot create portable runtime event callback");
        return nullptr;
    }
    auto handle = std::make_unique<RunHandle>();
    handle->state = state;
    napi_value external = nullptr;
    if (napi_create_external(env, handle.get(), FinalizeHandle, nullptr, &external) != napi_ok) {
        UnbindFailedCreate(state.get());
        InitFailure(env, "Forge: cannot create portable runtime handle");
        return nullptr;
    }
    handle.release();
    return external;
}

bool StartLegacy(const std::shared_ptr<RunState> &state) {
    if (state->interop || !ClaimBackend(state.get())) return false;
    state->accepted = true;
    try {
        std::thread(RunOnWorker, state).detach();
    } catch (const std::exception &) {
        state->accepted = false;
        ReleaseReservation(state->reservation, true);
        return false;
    }
    return true;
}

napi_value Run(napi_env env, napi_callback_info info) {
    size_t argc = 5;
    napi_value args[5] = {nullptr, nullptr, nullptr, nullptr, nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc != 5) return Boolean(env, false);
    auto state = ReadHandle(env, args[0]);
    if (state == nullptr || state->accepted) return Boolean(env, false);
    std::string project, entry, cache;
    if (!ReadString(env, args[1], &project) || !ReadString(env, args[2], &entry) ||
        !ReadString(env, args[4], &cache) || !ResolvePath(cache, &cache)) return Boolean(env, false);
    bool array = false;
    uint32_t length = 0;
    if (napi_is_array(env, args[3], &array) != napi_ok || !array ||
        napi_get_array_length(env, args[3], &length) != napi_ok || length == 0) return Boolean(env, false);
    std::vector<std::string> sources;
    for (uint32_t index = 0; index < length; ++index) {
        napi_value value = nullptr;
        std::string source;
        if (napi_get_element(env, args[3], index, &value) != napi_ok || !ReadString(env, value, &source)) return Boolean(env, false);
        sources.push_back(std::move(source));
    }
    struct stat cacheInfo;
    if (!ValidateSources(&project, &entry, &sources) || stat(cache.c_str(), &cacheInfo) != 0 ||
        !S_ISDIR(cacheInfo.st_mode) || access(cache.c_str(), W_OK | X_OK) != 0) return Boolean(env, false);
    state->analyzing = false;
    state->mode = RunState::Mode::Project;
    state->arguments.clear();
    state->project = std::move(project);
    state->entry = std::move(entry);
    state->cache = std::move(cache);
    state->sources = std::move(sources);
    return Boolean(env, StartLegacy(state));
}

napi_value Analyze(napi_env env, napi_callback_info info) {
    size_t argc = 6;
    napi_value args[6] = {nullptr, nullptr, nullptr, nullptr, nullptr, nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc != 6) return Boolean(env, false);
    auto state = ReadHandle(env, args[0]);
    if (state == nullptr || state->accepted) return Boolean(env, false);
    std::string project, active, cache;
    bool cpp = false, array = false;
    uint32_t length = 0;
    if (!ReadString(env, args[1], &project, 16384) || !ResolvePath(project, &project) ||
        !ReadString(env, args[2], &active, 16384) || active.empty() || active.front() != '/' ||
        !ReadString(env, args[5], &cache, 16384) || !ResolvePath(cache, &cache) ||
        napi_get_value_bool(env, args[3], &cpp) != napi_ok ||
        napi_is_array(env, args[4], &array) != napi_ok || !array ||
        napi_get_array_length(env, args[4], &length) != napi_ok || length == 0 || length > 64) return Boolean(env, false);
    std::vector<std::string> paths, texts;
    size_t bytes = 0;
    for (uint32_t index = 0; index < length; ++index) {
        napi_value document = nullptr, pathValue = nullptr, textValue = nullptr;
        std::string path, text;
        if (napi_get_element(env, args[4], index, &document) != napi_ok ||
            napi_get_named_property(env, document, "path", &pathValue) != napi_ok ||
            napi_get_named_property(env, document, "text", &textValue) != napi_ok ||
            !ReadString(env, pathValue, &path, 16384) || path.empty() || path.front() != '/' ||
            !ReadString(env, textValue, &text, 16 * 1024 * 1024 - bytes)) return Boolean(env, false);
        bytes += text.size();
        paths.push_back(std::move(path));
        texts.push_back(std::move(text));
    }
    state->analyzing = true;
    state->mode = RunState::Mode::Project;
    state->arguments.clear();
    state->analysisCpp = cpp;
    state->project = std::move(project);
    state->entry = std::move(active);
    state->sources = std::move(paths);
    state->analysisText = std::move(texts);
    state->cache = std::move(cache);
    return Boolean(env, StartLegacy(state));
}

bool WithinProject(const std::string &project, const std::string &path) {
    const std::string prefix = Join(project, "");
    return path == project || path.compare(0, prefix.size(), prefix) == 0;
}

napi_value Terminal(napi_env env, napi_callback_info info) {
    size_t argc = 6;
    napi_value args[6] = {nullptr, nullptr, nullptr, nullptr, nullptr, nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc != 6) return Boolean(env, false);
    auto state = ReadHandle(env, args[0]);
    if (state == nullptr || state->accepted) return Boolean(env, false);
    std::string project, workingDirectory, command, cache;
    if (!ReadString(env, args[1], &project) || !ResolvePath(project, &project) ||
        !ReadString(env, args[2], &workingDirectory) || !ResolvePath(workingDirectory, &workingDirectory) ||
        !ReadString(env, args[3], &command) || command.empty() ||
        !ReadString(env, args[5], &cache) || !ResolvePath(cache, &cache) ||
        !WithinProject(project, workingDirectory)) return Boolean(env, false);
    struct stat infoProject, infoCwd, infoCache;
    if (stat(project.c_str(), &infoProject) != 0 || !S_ISDIR(infoProject.st_mode) ||
        stat(workingDirectory.c_str(), &infoCwd) != 0 || !S_ISDIR(infoCwd.st_mode) ||
        access(workingDirectory.c_str(), R_OK | X_OK) != 0 ||
        stat(cache.c_str(), &infoCache) != 0 || !S_ISDIR(infoCache.st_mode) ||
        access(cache.c_str(), W_OK | X_OK) != 0) return Boolean(env, false);
    bool array = false;
    uint32_t length = 0;
    if (napi_is_array(env, args[4], &array) != napi_ok || !array ||
        napi_get_array_length(env, args[4], &length) != napi_ok || length > 4096) return Boolean(env, false);
    std::vector<std::string> arguments;
    for (uint32_t index = 0; index < length; ++index) {
        napi_value value = nullptr;
        std::string argument;
        if (napi_get_element(env, args[4], index, &value) != napi_ok ||
            !ReadString(env, value, &argument)) return Boolean(env, false);
        arguments.push_back(std::move(argument));
    }
    const bool compiler = command == "clang" || command == "clang++";
    std::string module;
    if (!compiler) {
        if ((command.compare(0, 2, "./") != 0 && command.compare(0, 3, "../") != 0) ||
            !ResolvePath(Join(workingDirectory, command), &module) ||
            !WithinProject(project, module) || !IsRegular(module)) return Boolean(env, false);
    }
    state->analyzing = false;
    state->mode = compiler ? RunState::Mode::Compiler : RunState::Mode::Program;
    state->project = std::move(project);
    state->workingDirectory = std::move(workingDirectory);
    state->entry = std::move(module);
    state->command = std::move(command);
    state->arguments = std::move(arguments);
    state->cache = std::move(cache);
    return Boolean(env, StartLegacy(state));
}

napi_value CreateInterop(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value argument = nullptr, root = nullptr, lease = nullptr;
    if (napi_get_cb_info(env, info, &argc, &argument, nullptr, nullptr) != napi_ok || argc != 1 ||
        napi_get_named_property(env, argument, "toolchainRoot", &root) != napi_ok ||
        napi_get_named_property(env, argument, "backendLease", &lease) != napi_ok) {
        InitFailure(env, "Forge: createInterop requires toolchainRoot and backendLease");
        return nullptr;
    }
    auto state = std::make_shared<RunState>();
    if (!ReadSdkRoot(env, root, state.get())) return nullptr;
    state->interop = true;
    auto handle = std::make_unique<RunHandle>();
    handle->state = state;
    // Binding follows successful allocation. Failed create leaves the lease
    // unlaunched and releasable; supplied invalid leases never auto-acquire.
    if (!BindReservation(state.get(), ReadLease(env, lease))) {
        InitFailure(env, "Forge: backendLease must be an unconsumed native reservation");
        return nullptr;
    }
    napi_value external = nullptr;
    if (napi_create_external(env, handle.get(), FinalizeHandle, nullptr, &external) != napi_ok) {
        UnbindFailedCreate(state.get());
        return nullptr;
    }
    handle.release();
    return external;
}

bool ValidFiniteUtf8(const std::vector<uint8_t> &bytes) {
    for (size_t offset = 0; offset < bytes.size();) {
        const uint8_t lead = bytes[offset];
        if (lead == 0) return false;
        const size_t width = lead < 0x80 ? 1 : lead >= 0xc2 && lead <= 0xdf ? 2 :
            lead >= 0xe0 && lead <= 0xef ? 3 : lead >= 0xf0 && lead <= 0xf4 ? 4 : 0;
        if (width == 0 || width > bytes.size() - offset) return false;
        for (size_t index = 1; index < width; ++index) {
            const uint8_t next = bytes[offset + index];
            if ((next & 0xc0) != 0x80 || (index == 1 &&
                ((lead == 0xe0 && next < 0xa0) || (lead == 0xed && next >= 0xa0) ||
                 (lead == 0xf0 && next < 0x90) || (lead == 0xf4 && next >= 0x90)))) return false;
        }
        offset += width;
    }
    return true;
}

bool ReadInteropRequest(napi_env env, napi_value request, RunState *state) {
    const auto receivedAt = std::chrono::steady_clock::now();
    napi_value action = nullptr, project = nullptr, entry = nullptr, cache = nullptr,
        present = nullptr, input = nullptr, argv = nullptr, timeout = nullptr;
    std::string actionName, projectPath, entryPath, cachePath;
    bool stdinPresent = false, array = false;
    uint32_t count = 0;
    double budget = 0;
    if (napi_get_named_property(env, request, "action", &action) != napi_ok ||
        napi_get_named_property(env, request, "projectPath", &project) != napi_ok ||
        napi_get_named_property(env, request, "entryFile", &entry) != napi_ok ||
        napi_get_named_property(env, request, "cacheDirectory", &cache) != napi_ok ||
        napi_get_named_property(env, request, "stdinPresent", &present) != napi_ok ||
        napi_get_named_property(env, request, "stdin", &input) != napi_ok ||
        napi_get_named_property(env, request, "argv", &argv) != napi_ok ||
        napi_get_named_property(env, request, "timeoutMs", &timeout) != napi_ok ||
        !ReadString(env, action, &actionName, 7) || (actionName != "compile" && actionName != "run") ||
        !ReadString(env, project, &projectPath, 4096) || !ReadString(env, entry, &entryPath, 4096) ||
        !ReadString(env, cache, &cachePath, 4096) || !ResolvePath(cachePath, &cachePath) ||
        napi_get_value_bool(env, present, &stdinPresent) != napi_ok ||
        napi_get_value_double(env, timeout, &budget) != napi_ok || !std::isfinite(budget) ||
        budget <= 0 || budget > 120000 || std::floor(budget) != budget ||
        napi_is_array(env, argv, &array) != napi_ok || !array ||
        napi_get_array_length(env, argv, &count) != napi_ok || count > 64) return false;
    napi_value keys = nullptr;
    uint32_t keyCount = 0;
    if (napi_get_property_names(env, request, &keys) != napi_ok ||
        napi_get_array_length(env, keys, &keyCount) != napi_ok || keyCount != 8) return false;
    const std::set<std::string> allowed{"action", "projectPath", "entryFile", "cacheDirectory",
        "stdinPresent", "stdin", "argv", "timeoutMs"};
    for (uint32_t index = 0; index < keyCount; ++index) {
        napi_value key = nullptr;
        std::string name;
        if (napi_get_element(env, keys, index, &key) != napi_ok || !ReadString(env, key, &name, 32) ||
            allowed.count(name) != 1) return false;
    }
    // No options/source-list native field: Core admission enforces empty options,
    // and only this one explicit entry reaches the compiler.
    napi_typedarray_type inputType;
    size_t inputLength = 0, byteOffset = 0;
    void *inputData = nullptr;
    napi_value buffer = nullptr;
    if (napi_get_typedarray_info(env, input, &inputType, &inputLength, &inputData, &buffer, &byteOffset) != napi_ok ||
        inputType != napi_uint8_array || inputLength > 4096 || (inputLength != 0 && inputData == nullptr) ||
        (!stdinPresent && inputLength != 0) || (actionName == "compile" && (stdinPresent || inputLength != 0))) return false;
    std::vector<uint8_t> finiteInput;
    if (inputLength != 0) {
        const auto *bytes = static_cast<const uint8_t *>(inputData);
        if (memchr(bytes, 0, inputLength) != nullptr) return false;
        // Copy before any further JS getter can detach/mutate its ArrayBuffer.
        finiteInput.assign(bytes, bytes + inputLength);
        if (!ValidFiniteUtf8(finiteInput)) return false;
    }
    std::vector<std::string> arguments;
    size_t argumentBytes = 0;
    for (uint32_t index = 0; index < count; ++index) {
        napi_value item = nullptr;
        std::string text;
        if (napi_get_element(env, argv, index, &item) != napi_ok || !ReadString(env, item, &text, 4096)) return false;
        argumentBytes += text.size();
        if (argumentBytes > 16384) return false;
        arguments.push_back(std::move(text));
    }
    std::vector<std::string> sources{entryPath};
    struct stat info;
    if (!ValidateSources(&projectPath, &entryPath, &sources) || stat(cachePath.c_str(), &info) != 0 ||
        !S_ISDIR(info.st_mode) || access(cachePath.c_str(), W_OK | X_OK) != 0) return false;
    state->project = std::move(projectPath);
    state->entry = std::move(entryPath);
    state->sources = std::move(sources);
    state->cache = std::move(cachePath);
    state->arguments = std::move(arguments);
    state->compileOnly = actionName == "compile";
    state->stdinPresent = stdinPresent;
    state->stdinBytes = std::move(finiteInput);
    state->deadline = receivedAt + std::chrono::milliseconds(static_cast<int64_t>(budget));
    return true;
}

struct InteropWork {
    std::shared_ptr<RunState> state;
    napi_async_work work = nullptr;
    napi_deferred deferred = nullptr;
    RunHandle *handle = nullptr;
    napi_ref handleReference = nullptr;
    bool stop = false;
};

void ExecuteInterop(napi_env, void *data) {
    auto *work = static_cast<InteropWork *>(data);
    auto *state = work->state.get();
    if (work->stop) {
        {
            std::unique_lock<std::mutex> lock(state->lifecycleMutex);
            state->lifecycleChanged.wait(lock, [&] { return state->workerFinished; });
        }
        CleanupInterop(state);
        return;
    }
    std::thread watchdog;
    int code = 127;
    try {
        watchdog = std::thread([state] {
            std::unique_lock<std::mutex> lock(state->lifecycleMutex);
            if (!state->lifecycleChanged.wait_until(lock, state->deadline, [&] { return state->watchdogDone; })) {
                lock.unlock();
                Stopped(state);
            }
        });
        if (!Stopped(state)) {
            std::string canonical;
            if (!ResolvePath(state->cache, &canonical) || !CacheIdentity(state->reservation, canonical)) {
                throw std::runtime_error("Backend cache directory identity changed");
            }
            const std::string pattern = Join(canonical, "qfli-wasi-XXXXXX");
            std::vector<char> name(pattern.begin(), pattern.end());
            name.push_back('\0');
            if (mkdtemp(name.data()) == nullptr) throw std::system_error(errno, std::generic_category(), "Cannot create interop scratch");
            state->scratch = name.data();
            OwnedFd scratch(open(state->scratch.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC),
                &state->descriptorsClosed);
            struct stat scratchInfo;
            if (scratch.value < 0 || fstat(scratch.value, &scratchInfo) != 0 ||
                !CacheIdentity(state->reservation, canonical)) throw std::runtime_error("Interop scratch identity changed");
            state->scratchDevice = scratchInfo.st_dev;
            state->scratchInode = scratchInfo.st_ino;
            if (!scratch.Reset()) throw std::runtime_error("Cannot close interop scratch directory");
            if (!Stopped(state)) code = Execute(state, state->scratch);
        }
    } catch (const std::exception &error) {
        ReportFailure(state, -1, false, error.what());
    } catch (...) {
        ReportFailure(state, -1, false, "Interop compiler/interpreter failed");
    }
    DestroySessions(state);
    try {
        for (int index = 0; index < 2; ++index) InteropOutput(state, index != 0, "", 0, true);
    } catch (...) {
        RequestCancel(state);
    }
    {
        std::lock_guard<std::mutex> lock(state->lifecycleMutex);
        state->watchdogDone = true;
    }
    state->lifecycleChanged.notify_all();
    if (watchdog.joinable()) watchdog.join();
    state->runtimeStopped = true;
    const bool cleaned = CleanupInterop(state);
    if (!cleaned && code == 0) code = 127;
    if (Stopped(state)) code = StoppedCode(state);
    if (state->artifact.empty() && state->compileOnly && code == 0) code = 127;
    if (code != 0 || !cleaned) std::vector<uint8_t>().swap(state->artifact);
    state->exitCode = code;
    {
        std::lock_guard<std::mutex> lock(state->lifecycleMutex);
        state->workerFinished = true;
    }
    state->lifecycleChanged.notify_all();
}

bool SetBoolean(napi_env env, napi_value object, const char *key, bool flag) {
    napi_value value = nullptr;
    return napi_get_boolean(env, flag, &value) == napi_ok && napi_set_named_property(env, object, key, value) == napi_ok;
}

napi_value NativeStopOutcome(napi_env env, RunState *state) {
    std::lock_guard<std::mutex> lock(state->cleanupMutex);
    napi_value result = nullptr;
    if (napi_create_object(env, &result) != napi_ok ||
        !SetBoolean(env, result, "runtimeStopped", state->runtimeStopped) ||
        !SetBoolean(env, result, "resourcesReleased", state->resourcesReleased)) return nullptr;
    return result;
}

void CompleteInterop(napi_env env, napi_status status, void *data) {
    std::unique_ptr<InteropWork> work(static_cast<InteropWork *>(data));
    auto *state = work->state.get();
    napi_value result = nullptr;
    if (work->stop) {
        result = NativeStopOutcome(env, state);
        // A failed cleanup can be retried after its owner repairs the resource.
        if (!state->resourcesReleased && work->handle->stopPromise != nullptr) {
            napi_delete_reference(env, work->handle->stopPromise);
            work->handle->stopPromise = nullptr;
        }
    } else {
        if (Stopped(state)) { state->exitCode = StoppedCode(state); state->artifact.clear(); }
        napi_value code = nullptr, text = nullptr, arrayBuffer = nullptr, artifact = nullptr;
        void *storage = nullptr;
        if (napi_create_object(env, &result) != napi_ok ||
            napi_create_int32(env, state->exitCode, &code) != napi_ok ||
            napi_set_named_property(env, result, "exitCode", code) != napi_ok ||
            napi_create_string_utf8(env, state->retainedText.data(), state->retainedText.size(), &text) != napi_ok ||
            napi_set_named_property(env, result, "text", text) != napi_ok ||
            !SetBoolean(env, result, "outputTruncated", state->outputTruncated) ||
            napi_create_arraybuffer(env, state->artifact.size(), &storage, &arrayBuffer) != napi_ok) result = nullptr;
        if (result != nullptr) {
            if (!state->artifact.empty()) memcpy(storage, state->artifact.data(), state->artifact.size());
            if (napi_create_typedarray(env, napi_uint8_array, state->artifact.size(), arrayBuffer, 0, &artifact) != napi_ok ||
                napi_set_named_property(env, result, "artifact", artifact) != napi_ok) result = nullptr;
        }
        if (result != nullptr && Stopped(state)) {
            napi_value stoppedCode = nullptr, emptyBuffer = nullptr, emptyArtifact = nullptr;
            void *empty = nullptr;
            state->exitCode = StoppedCode(state);
            if (napi_create_int32(env, state->exitCode, &stoppedCode) != napi_ok ||
                napi_set_named_property(env, result, "exitCode", stoppedCode) != napi_ok ||
                napi_create_arraybuffer(env, 0, &empty, &emptyBuffer) != napi_ok ||
                napi_create_typedarray(env, napi_uint8_array, 0, emptyBuffer, 0, &emptyArtifact) != napi_ok ||
                napi_set_named_property(env, result, "artifact", emptyArtifact) != napi_ok) result = nullptr;
        }
        std::vector<uint8_t>().swap(state->artifact);
        state->completionDelivered = true;
    }
    if (status == napi_ok && result != nullptr) {
        napi_resolve_deferred(env, work->deferred, result);
    } else {
        napi_value message = nullptr, error = nullptr;
        napi_create_string_utf8(env, "Interop native completion failed", NAPI_AUTO_LENGTH, &message);
        napi_create_error(env, nullptr, message, &error);
        napi_reject_deferred(env, work->deferred, error);
    }
    if (work->handleReference != nullptr) napi_delete_reference(env, work->handleReference);
    napi_delete_async_work(env, work->work);
}

napi_value StartInterop(napi_env env, napi_callback_info info) {
    size_t argc = 2;
    napi_value args[2] = {nullptr, nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) != napi_ok || argc != 2) return nullptr;
    auto state = ReadHandle(env, args[0]);
    if (state == nullptr || !state->interop || state->accepted || state->configuring || state->cancelled.load()) {
        napi_throw_error(env, "QFLI_INTEROP_INVALID", "Interop request is invalid or already stopped");
        return nullptr;
    }
    state->configuring = true;
    const bool valid = ReadInteropRequest(env, args[1], state.get());
    state->configuring = false;
    if (!valid || state->cancelled.load()) {
        std::vector<uint8_t>().swap(state->stdinBytes);
        bool pending = false;
        napi_is_exception_pending(env, &pending);
        if (!pending) napi_throw_error(env, "QFLI_INTEROP_INVALID", "Interop request is invalid or already stopped");
        return nullptr;
    }
    auto work = std::make_unique<InteropWork>();
    work->state = state;
    napi_value name = nullptr, promise = nullptr;
    if (napi_create_string_utf8(env, "qfli_interop_start", NAPI_AUTO_LENGTH, &name) != napi_ok ||
        napi_create_promise(env, &work->deferred, &promise) != napi_ok ||
        napi_create_async_work(env, nullptr, name, ExecuteInterop, CompleteInterop, work.get(), &work->work) != napi_ok) {
        napi_throw_error(env, "QFLI_INTEROP_START", "Cannot allocate native interop work");
        return nullptr;
    }
    if (!ClaimBackend(state.get())) {
        napi_delete_async_work(env, work->work);
        napi_throw_error(env, "QFLI_INTEROP_BUSY", "Backend lease is busy, consumed or bound to another cache directory");
        return nullptr;
    }
    state->accepted = true;
    if (napi_queue_async_work(env, work->work) != napi_ok) {
        RequestCancel(state.get());
        state->runtimeStopped = true;
        state->resourcesReleased = ReleaseReservation(state->reservation, true);
        state->workerFinished = true;
        napi_delete_async_work(env, work->work);
        napi_throw_error(env, "QFLI_INTEROP_START", "Cannot queue native interop work");
        return nullptr;
    }
    work.release();
    return promise;
}

napi_value StopAndRelease(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value argument = nullptr;
    if (napi_get_cb_info(env, info, &argc, &argument, nullptr, nullptr) != napi_ok || argc != 1) return nullptr;
    auto *handle = ReadRunHandle(env, argument);
    if (handle == nullptr || handle->state == nullptr || !handle->state->interop) {
        napi_throw_error(env, "QFLI_INTEROP_INVALID", "Expected an interop native handle");
        return nullptr;
    }
    auto state = handle->state;
    if (handle->stopPromise != nullptr) {
        napi_value promise = nullptr;
        napi_get_reference_value(env, handle->stopPromise, &promise);
        return promise;
    }
    if (!state->completionDelivered) RequestCancel(state.get());
    if (!state->accepted) {
        std::vector<uint8_t>().swap(state->stdinBytes);
        state->runtimeStopped = true;
        state->resourcesReleased = ReleaseReservation(state->reservation);
        state->workerFinished = true;
        napi_value promise = nullptr;
        napi_deferred deferred = nullptr;
        napi_create_promise(env, &deferred, &promise);
        napi_resolve_deferred(env, deferred, NativeStopOutcome(env, state.get()));
        return promise;
    }
    auto work = std::make_unique<InteropWork>();
    work->state = state;
    work->handle = handle;
    work->stop = true;
    napi_value name = nullptr, promise = nullptr;
    napi_value holder = nullptr;
    if (napi_create_string_utf8(env, "qfli_interop_stop", NAPI_AUTO_LENGTH, &name) != napi_ok ||
        napi_create_promise(env, &work->deferred, &promise) != napi_ok ||
        napi_create_object(env, &holder) != napi_ok || napi_set_named_property(env, holder, "handle", argument) != napi_ok ||
        napi_create_reference(env, holder, 1, &work->handleReference) != napi_ok ||
        napi_create_reference(env, promise, 1, &handle->stopPromise) != napi_ok ||
        napi_create_async_work(env, nullptr, name, ExecuteInterop, CompleteInterop, work.get(), &work->work) != napi_ok ||
        napi_queue_async_work(env, work->work) != napi_ok) {
        if (work->work != nullptr) napi_delete_async_work(env, work->work);
        if (work->handleReference != nullptr) napi_delete_reference(env, work->handleReference);
        if (handle->stopPromise != nullptr) { napi_delete_reference(env, handle->stopPromise); handle->stopPromise = nullptr; }
        napi_throw_error(env, "QFLI_INTEROP_STOP", "Cannot queue native cleanup wait");
        return nullptr;
    }
    work.release();
    return promise;
}

napi_value Cancel(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value args[1] = {nullptr};
    if (napi_get_cb_info(env, info, &argc, args, nullptr, nullptr) == napi_ok && argc == 1) {
        RequestCancel(ReadHandle(env, args[0]).get());
    }
    return nullptr;
}

napi_value Destroy(napi_env env, napi_callback_info info) {
    size_t argc = 1;
    napi_value argument = nullptr;
    if (napi_get_cb_info(env, info, &argc, &argument, nullptr, nullptr) == napi_ok && argc == 1) {
        auto *handle = ReadRunHandle(env, argument);
        if (handle != nullptr && handle->state != nullptr) {
            RequestCancel(handle->state.get());
            // Interop retains its state for the separate truthful cleanup wait.
            if (!handle->state->interop) {
                if (!handle->state->accepted) ReleaseReservation(handle->state->reservation);
                handle->state.reset();
            }
        }
    }
    return nullptr;
}
} // namespace

static napi_value Init(napi_env env, napi_value exports) {
    napi_property_descriptor properties[] = {
        {"reserveBackend", nullptr, ReserveBackend, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"releaseBackend", nullptr, ReleaseBackend, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"createInterop", nullptr, CreateInterop, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"startInterop", nullptr, StartInterop, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"stopAndRelease", nullptr, StopAndRelease, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"create", nullptr, Create, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"run", nullptr, Run, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"analyze", nullptr, Analyze, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"terminal", nullptr, Terminal, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"cancel", nullptr, Cancel, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"destroy", nullptr, Destroy, nullptr, nullptr, nullptr, napi_default, nullptr},
    };
    napi_define_properties(env, exports, sizeof(properties) / sizeof(properties[0]), properties);
    return exports;
}

static napi_module qfliOhosPortableModule = {
    .nm_version = 1,
    .nm_flags = 0,
    .nm_filename = nullptr,
    .nm_register_func = Init,
    .nm_modname = "qfli_ohos_runner",
    .nm_priv = nullptr,
    .reserved = {nullptr},
};

extern "C" __attribute__((constructor)) void RegisterQfliOhosPortableModule(void) {
    napi_module_register(&qfliOhosPortableModule);
}
