#define _GNU_SOURCE
#include "android-toolchain-driver-private.h"
#include "android-toolchain-driver-sha256.h"

#include <dirent.h>
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#if defined(QFLI_DRIVER_HOST_TEST) && defined(__ANDROID__)
#error "QFLI_DRIVER_HOST_TEST is forbidden for Android production builds"
#endif

static bool component_valid(const char *text, size_t length) {
    if (length == 0 || length > 255u ||
        (length == 1u && text[0] == '.') ||
        (length == 2u && text[0] == '.' && text[1] == '.')) return false;
    for (size_t i = 0; i < length; ++i) {
        if ((unsigned char)text[i] < 0x20u ||
            (unsigned char)text[i] == 0x7fu || text[i] == '\\') return false;
    }
    return true;
}

static int walk(int directory, const char *path, int flags) {
#if defined(O_PATH) && defined(O_DIRECTORY) && defined(O_NOFOLLOW)
    const char *start = path;
    for (;;) {
        const char *slash = strchr(start, '/');
        const size_t length = slash == NULL ? strlen(start) : (size_t)(slash - start);
        if (!component_valid(start, length)) { close(directory); return -1; }
        char name[256];
        memcpy(name, start, length);
        name[length] = '\0';
        const int next = slash == NULL
            ? openat(directory, name, flags | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
            : openat(directory, name, O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        close(directory);
        if (next < 0 || slash == NULL) return next;
        directory = next;
        start = slash + 1;
    }
#else
    (void)path; (void)flags;
    close(directory);
    return -1;
#endif
}

int qfli_driver_open_absolute(const char *path, int flags) {
#if defined(O_PATH) && defined(O_DIRECTORY) && defined(O_NOFOLLOW)
    if (path == NULL || path[0] != '/' || strlen(path) >= QFLI_DRIVER_PATH_CAPACITY) return -1;
    const int root = open("/", O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    return root < 0 ? -1 : walk(root, path + 1, flags);
#else
    (void)path; (void)flags;
    return -1;
#endif
}

int qfli_driver_open_relative(int root, const char *path, int flags) {
    if (root < 0 || path == NULL || path[0] == '/' ||
        strlen(path) >= QFLI_DRIVER_PATH_CAPACITY) return -1;
    const int copy = fcntl(root, F_DUPFD_CLOEXEC, 3);
    return copy < 0 ? -1 : walk(copy, path, flags);
}

bool qfli_driver_join(char *output, size_t capacity,
                       const char *root, const char *relative) {
    const size_t a = strlen(root), b = strlen(relative);
    if (a >= capacity || b >= capacity - a || a + b + 1u >= capacity) return false;
    memcpy(output, root, a);
    output[a] = '/';
    memcpy(output + a + 1u, relative, b + 1u);
    return true;
}

bool qfli_driver_same_file(const struct stat *left, const struct stat *right) {
    return left->st_dev == right->st_dev && left->st_ino == right->st_ino &&
           left->st_size == right->st_size && left->st_mode == right->st_mode &&
           left->st_uid == right->st_uid && left->st_nlink == right->st_nlink &&
           left->st_mtim.tv_sec == right->st_mtim.tv_sec &&
           left->st_mtim.tv_nsec == right->st_mtim.tv_nsec &&
           left->st_ctim.tv_sec == right->st_ctim.tv_sec &&
           left->st_ctim.tv_nsec == right->st_ctim.tv_nsec;
}

bool qfli_driver_hash_fd(int fd, uint64_t maximum, char hex[65], uint64_t *size) {
    struct stat before, after;
    if (fstat(fd, &before) != 0 || !S_ISREG(before.st_mode) || before.st_size < 0 ||
        (uint64_t)before.st_size > maximum) return false;
    qfli_driver_sha256 hash;
    qfli_driver_sha256_init(&hash);
    unsigned char bytes[8192];
    uint64_t offset = 0;
    for (;;) {
        const ssize_t count = pread(fd, bytes, sizeof(bytes), (off_t)offset);
        if (count < 0) { if (errno == EINTR) continue; return false; }
        if (count == 0) break;
        if ((uint64_t)count > maximum - offset) return false;
        qfli_driver_sha256_update(&hash, bytes, (size_t)count);
        offset += (uint64_t)count;
    }
    if (offset != (uint64_t)before.st_size || fstat(fd, &after) != 0 ||
        !qfli_driver_same_file(&before, &after)) return false;
    unsigned char digest[32];
    qfli_driver_sha256_final(&hash, digest);
    qfli_driver_sha256_hex(digest, hex);
    *size = offset;
    return true;
}

static bool read_at(int fd, void *buffer, size_t length, uint64_t offset) {
    unsigned char *bytes = buffer;
    while (length != 0) {
        const ssize_t count = pread(fd, bytes, length, (off_t)offset);
        if (count < 0) { if (errno == EINTR) continue; return false; }
        if (count == 0) return false;
        bytes += count;
        length -= (size_t)count;
        offset += (uint64_t)count;
    }
    return true;
}

bool qfli_driver_verify_shared(int fd, const char *abi) {
    Elf64_Ehdr header;
    struct stat file;
    if (fstat(fd, &file) != 0 || !S_ISREG(file.st_mode) || file.st_size < 64 ||
        !read_at(fd, &header, sizeof(header), 0)) return false;
    const uint16_t machine = strcmp(abi, "arm64-v8a") == 0 ? EM_AARCH64 : EM_X86_64;
    if (memcmp(header.e_ident, ELFMAG, SELFMAG) != 0 ||
        header.e_ident[EI_CLASS] != ELFCLASS64 || header.e_ident[EI_DATA] != ELFDATA2LSB ||
        header.e_ident[EI_VERSION] != EV_CURRENT || header.e_version != EV_CURRENT ||
        header.e_type != ET_DYN || header.e_machine != machine || header.e_entry != 0 ||
        header.e_ehsize != sizeof(header) || header.e_phentsize != sizeof(Elf64_Phdr) ||
        header.e_phnum == 0 || header.e_phnum > 256u ||
        header.e_phoff > (uint64_t)file.st_size ||
        (uint64_t)header.e_phnum * sizeof(Elf64_Phdr) >
            (uint64_t)file.st_size - header.e_phoff) return false;
    bool loads = false, dynamic = false;
    for (size_t i = 0; i < header.e_phnum; ++i) {
        Elf64_Phdr segment;
        if (!read_at(fd, &segment, sizeof(segment), header.e_phoff + i * sizeof(segment)) ||
            segment.p_offset > (uint64_t)file.st_size ||
            segment.p_filesz > (uint64_t)file.st_size - segment.p_offset) return false;
        if (segment.p_type == PT_INTERP) return false;
        if (segment.p_type == PT_LOAD) {
            if (segment.p_align < 16384u || (segment.p_align & (segment.p_align - 1u)) != 0 ||
                segment.p_memsz < segment.p_filesz ||
                (segment.p_vaddr & 16383u) != (segment.p_offset & 16383u) ||
                (segment.p_flags & (PF_W | PF_X)) == (PF_W | PF_X)) return false;
            loads = true;
        }
        if (segment.p_type == PT_DYNAMIC) {
            if (dynamic || segment.p_filesz / sizeof(Elf64_Dyn) > 65536u) return false;
            dynamic = true;
            bool terminated = false;
            for (uint64_t j = 0; j < segment.p_filesz / sizeof(Elf64_Dyn); ++j) {
                Elf64_Dyn entry;
                if (!read_at(fd, &entry, sizeof(entry), segment.p_offset + j * sizeof(entry))) return false;
                if (entry.d_tag == DT_NULL) { terminated = true; break; }
                if (entry.d_tag == DT_TEXTREL ||
                    (entry.d_tag == DT_FLAGS && (entry.d_un.d_val & DF_TEXTREL) != 0) ||
                    (entry.d_tag == DT_FLAGS_1 && (entry.d_un.d_val & DF_1_PIE) != 0)) return false;
            }
            if (!terminated) return false;
        }
    }
    return loads && dynamic;
}

/* The installed Clang and LLD files are executable PIEs despite their .so
 * names. Verify the actual ELF role before passing either fixed sibling to
 * execve; a JNI DSO must never be accepted as a command. */
bool qfli_driver_verify_pie(int fd, const char *abi) {
    Elf64_Ehdr header;
    struct stat file;
    if (fstat(fd, &file) != 0 || !S_ISREG(file.st_mode) || file.st_size < 64 ||
        !read_at(fd, &header, sizeof(header), 0)) return false;
    const uint16_t machine = strcmp(abi, "arm64-v8a") == 0 ? EM_AARCH64 : EM_X86_64;
    if (memcmp(header.e_ident, ELFMAG, SELFMAG) != 0 ||
        header.e_ident[EI_CLASS] != ELFCLASS64 || header.e_ident[EI_DATA] != ELFDATA2LSB ||
        header.e_ident[EI_VERSION] != EV_CURRENT || header.e_version != EV_CURRENT ||
        header.e_type != ET_DYN || header.e_machine != machine || header.e_entry == 0 ||
        header.e_ehsize != sizeof(header) || header.e_phentsize != sizeof(Elf64_Phdr) ||
        header.e_phnum == 0 || header.e_phnum > 256u ||
        header.e_phoff > (uint64_t)file.st_size ||
        (uint64_t)header.e_phnum * sizeof(Elf64_Phdr) >
            (uint64_t)file.st_size - header.e_phoff) return false;
    bool loads = false, dynamic = false, interpreter = false, pie = false;
    for (size_t i = 0; i < header.e_phnum; ++i) {
        Elf64_Phdr segment;
        if (!read_at(fd, &segment, sizeof(segment), header.e_phoff + i * sizeof(segment)) ||
            segment.p_offset > (uint64_t)file.st_size ||
            segment.p_filesz > (uint64_t)file.st_size - segment.p_offset) return false;
        if (segment.p_type == PT_INTERP) {
            char path[64];
            if (interpreter || segment.p_filesz == 0 || segment.p_filesz >= sizeof(path) ||
                !read_at(fd, path, (size_t)segment.p_filesz, segment.p_offset)) return false;
            path[segment.p_filesz] = '\0';
#if defined(QFLI_DRIVER_HOST_TEST) && defined(__x86_64__)
            if (strcmp(path, "/lib64/ld-linux-x86-64.so.2") != 0) return false;
#else
            if (strcmp(path, "/system/bin/linker64") != 0) return false;
#endif
            interpreter = true;
        } else if (segment.p_type == PT_LOAD) {
            if (segment.p_align < 16384u || (segment.p_align & (segment.p_align - 1u)) != 0 ||
                segment.p_memsz < segment.p_filesz ||
                (segment.p_vaddr & 16383u) != (segment.p_offset & 16383u) ||
                (segment.p_flags & (PF_W | PF_X)) == (PF_W | PF_X)) return false;
            loads = true;
        } else if (segment.p_type == PT_DYNAMIC) {
            if (dynamic || segment.p_filesz / sizeof(Elf64_Dyn) > 65536u) return false;
            dynamic = true;
            bool terminated = false;
            for (uint64_t j = 0; j < segment.p_filesz / sizeof(Elf64_Dyn); ++j) {
                Elf64_Dyn entry;
                if (!read_at(fd, &entry, sizeof(entry), segment.p_offset + j * sizeof(entry))) return false;
                if (entry.d_tag == DT_NULL) { terminated = true; break; }
                if (entry.d_tag == DT_TEXTREL ||
                    (entry.d_tag == DT_FLAGS && (entry.d_un.d_val & DF_TEXTREL) != 0)) return false;
                if (entry.d_tag == DT_FLAGS_1 && (entry.d_un.d_val & DF_1_PIE) != 0) pie = true;
            }
            if (!terminated) return false;
        }
    }
    return loads && dynamic && interpreter && pie;
}

static bool snapshot_visit(int directory, const char *prefix, size_t depth,
                           qfli_driver_snapshot *snapshot) {
    struct stat before, after;
    if (depth > QFLI_DRIVER_SNAPSHOT_DEPTH || fstat(directory, &before) != 0 ||
        before.st_uid != geteuid()) return false;
    const int copy = openat(directory, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (copy < 0) return false;
    DIR *stream = fdopendir(copy);
    if (stream == NULL) { close(copy); return false; }
    bool ok = true;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(stream);
        if (entry == NULL) { if (errno != 0) ok = false; break; }
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) continue;
        const size_t name_length = strlen(entry->d_name), prefix_length = strlen(prefix);
        const size_t length = prefix_length + (prefix_length != 0 ? 1u : 0u) + name_length;
        if (!component_valid(entry->d_name, name_length) || strchr(entry->d_name, ':') != NULL ||
            depth >= QFLI_DRIVER_SNAPSHOT_DEPTH || length > QFLI_TOOLCHAIN_REQUEST_MAX_ENTRY_BYTES) {
            ok = false; break;
        }
        char path[QFLI_TOOLCHAIN_REQUEST_MAX_ENTRY_BYTES + 1u];
        if (prefix_length != 0) {
            memcpy(path, prefix, prefix_length); path[prefix_length] = '/';
        }
        memcpy(path + prefix_length + (prefix_length != 0 ? 1u : 0u), entry->d_name, name_length + 1u);
        struct stat status;
        if (fstatat(directory, entry->d_name, &status, AT_SYMLINK_NOFOLLOW) != 0 ||
            status.st_uid != geteuid()) { ok = false; break; }
        if (S_ISDIR(status.st_mode)) {
            const int child = openat(directory, entry->d_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
            struct stat opened;
            if (child < 0) { ok = false; break; }
            ok = fstat(child, &opened) == 0 && qfli_driver_same_file(&status, &opened) &&
                 snapshot_visit(child, path, depth + 1u, snapshot);
            close(child);
            if (!ok) break;
        } else if (S_ISREG(status.st_mode)) {
            if (status.st_nlink != 1 || status.st_size < 0 ||
                snapshot->count == QFLI_DRIVER_SNAPSHOT_FILES ||
                (uint64_t)status.st_size > QFLI_DRIVER_SNAPSHOT_BYTES - snapshot->bytes) {
                ok = false; break;
            }
            const int fd = openat(directory, entry->d_name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
            struct stat opened;
            qfli_driver_snapshot_file *record = &snapshot->files[snapshot->count];
            uint64_t bytes = 0;
            if (fd < 0) { ok = false; break; }
            ok = fstat(fd, &opened) == 0 && qfli_driver_same_file(&status, &opened) &&
                 qfli_driver_hash_fd(fd, QFLI_DRIVER_SNAPSHOT_BYTES - snapshot->bytes,
                                    record->sha256, &bytes);
            close(fd);
            if (!ok) break;
            memcpy(record->path, path, length + 1u);
            record->identity = status;
            snapshot->bytes += bytes;
            ++snapshot->count;
        } else { ok = false; break; }
    }
    closedir(stream);
    return ok && fstat(directory, &after) == 0 && qfli_driver_same_file(&before, &after);
}

static int compare_paths(const void *left, const void *right) {
    const qfli_driver_snapshot_file *a = left, *b = right;
    return strcmp(a->path, b->path);
}

bool qfli_driver_snapshot_read(int root, qfli_driver_snapshot *snapshot) {
    memset(snapshot, 0, sizeof(*snapshot));
    snapshot->files = calloc(QFLI_DRIVER_SNAPSHOT_FILES, sizeof(*snapshot->files));
    if (snapshot->files == NULL) return false;
    if (!snapshot_visit(root, "", 0, snapshot)) {
        qfli_driver_snapshot_destroy(snapshot);
        return false;
    }
    qsort(snapshot->files, snapshot->count, sizeof(*snapshot->files), compare_paths);
    return true;
}

bool qfli_driver_snapshot_equal(const qfli_driver_snapshot *left,
                                 const qfli_driver_snapshot *right) {
    if (left->count != right->count || left->bytes != right->bytes) return false;
    for (size_t i = 0; i < left->count; ++i) {
        if (strcmp(left->files[i].path, right->files[i].path) != 0 ||
            strcmp(left->files[i].sha256, right->files[i].sha256) != 0 ||
            !qfli_driver_same_file(&left->files[i].identity, &right->files[i].identity)) return false;
    }
    return true;
}

void qfli_driver_snapshot_destroy(qfli_driver_snapshot *snapshot) {
    free(snapshot->files);
    memset(snapshot, 0, sizeof(*snapshot));
}

static int open_or_create_directory(int parent, const char *name) {
    if (!component_valid(name, strlen(name))) return -1;
    if (mkdirat(parent, name, 0700) != 0 && errno != EEXIST) return -1;
    return openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
}

static bool copy_one_file(int source_root, int destination_root,
                          const qfli_driver_snapshot_file *record) {
    char path[QFLI_TOOLCHAIN_REQUEST_MAX_ENTRY_BYTES + 1u];
    const size_t length = strlen(record->path);
    memcpy(path, record->path, length + 1u);
    int destination_parent = fcntl(destination_root, F_DUPFD_CLOEXEC, 3);
    if (destination_parent < 0) return false;
    char *component = path;
    bool ok = true;
    for (;;) {
        char *slash = strchr(component, '/');
        if (slash == NULL) break;
        *slash = '\0';
        const int next = open_or_create_directory(destination_parent, component);
        close(destination_parent);
        if (next < 0) return false;
        destination_parent = next;
        component = slash + 1;
    }
    const int source = qfli_driver_open_relative(source_root, record->path,
                                                O_RDONLY | O_NONBLOCK);
    if (source < 0) { close(destination_parent); return false; }
    struct stat before;
    if (fstat(source, &before) != 0 || !qfli_driver_same_file(&before, &record->identity)) {
        close(source); close(destination_parent); return false;
    }
    const int destination = openat(destination_parent, component,
                                  O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC,
                                  0600);
    if (destination < 0) { close(source); close(destination_parent); return false; }
    qfli_driver_sha256 hash;
    qfli_driver_sha256_init(&hash);
    unsigned char buffer[8192];
    uint64_t copied = 0;
    for (;;) {
        const ssize_t count = read(source, buffer, sizeof(buffer));
        if (count < 0 && errno == EINTR) continue;
        if (count < 0) { ok = false; break; }
        if (count == 0) break;
        if ((uint64_t)count > QFLI_DRIVER_SNAPSHOT_BYTES - copied) { ok = false; break; }
        size_t written = 0;
        while (written < (size_t)count) {
            const ssize_t amount = write(destination, buffer + written,
                                         (size_t)count - written);
            if (amount < 0 && errno == EINTR) continue;
            if (amount <= 0) { ok = false; break; }
            written += (size_t)amount;
        }
        if (!ok) break;
        qfli_driver_sha256_update(&hash, buffer, (size_t)count);
        copied += (uint64_t)count;
    }
    unsigned char digest[32];
    char hex[65];
    struct stat after;
    qfli_driver_sha256_final(&hash, digest);
    qfli_driver_sha256_hex(digest, hex);
    ok = ok && copied == (uint64_t)record->identity.st_size &&
         strcmp(hex, record->sha256) == 0 && fstat(source, &after) == 0 &&
         qfli_driver_same_file(&before, &after) && fchmod(destination, 0400) == 0;
    if (close(destination) != 0) ok = false;
    if (close(source) != 0) ok = false;
    close(destination_parent);
    return ok;
}

static bool seal_directories(int directory) {
    const int copy = openat(directory, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (copy < 0) return false;
    DIR *stream = fdopendir(copy);
    if (stream == NULL) { close(copy); return false; }
    bool ok = true;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(stream);
        if (entry == NULL) { if (errno != 0) ok = false; break; }
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) continue;
        struct stat status;
        if (fstatat(directory, entry->d_name, &status, AT_SYMLINK_NOFOLLOW) != 0) {
            ok = false; break;
        }
        if (!S_ISDIR(status.st_mode)) continue;
        const int child = openat(directory, entry->d_name,
                                 O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (child < 0 || !seal_directories(child) || fchmod(child, 0500) != 0) {
            if (child >= 0) close(child);
            ok = false; break;
        }
        close(child);
    }
    closedir(stream);
    return ok && fchmod(directory, 0500) == 0;
}

bool qfli_driver_snapshot_copy(int source_root, int destination_root,
                               const qfli_driver_snapshot *snapshot) {
    if (source_root < 0 || destination_root < 0 || snapshot == NULL ||
        snapshot->files == NULL || snapshot->count == 0) return false;
    struct stat before, after;
    if (fstat(source_root, &before) != 0 || before.st_uid != geteuid()) return false;
    for (size_t i = 0; i < snapshot->count; ++i) {
        if (!copy_one_file(source_root, destination_root, &snapshot->files[i])) return false;
    }
    qfli_driver_snapshot confirmation;
    if (!qfli_driver_snapshot_read(source_root, &confirmation)) return false;
    const bool unchanged = qfli_driver_snapshot_equal(snapshot, &confirmation);
    qfli_driver_snapshot_destroy(&confirmation);
    return unchanged && fstat(source_root, &after) == 0 &&
           qfli_driver_same_file(&before, &after) && seal_directories(destination_root);
}

static bool remove_directory_contents(int directory) {
    if (fchmod(directory, 0700) != 0) return false;
    const int copy = openat(directory, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (copy < 0) return false;
    DIR *stream = fdopendir(copy);
    if (stream == NULL) { close(copy); return false; }
    bool ok = true;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(stream);
        if (entry == NULL) { if (errno != 0) ok = false; break; }
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) continue;
        struct stat status;
        if (fstatat(directory, entry->d_name, &status, AT_SYMLINK_NOFOLLOW) != 0) {
            ok = false; break;
        }
        if (S_ISDIR(status.st_mode)) {
            const int child = openat(directory, entry->d_name,
                                     O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
            if (child < 0 || !remove_directory_contents(child)) {
                if (child >= 0) close(child);
                ok = false; break;
            }
            close(child);
            if (unlinkat(directory, entry->d_name, AT_REMOVEDIR) != 0) {
                ok = false; break;
            }
        } else if (unlinkat(directory, entry->d_name, 0) != 0) {
            ok = false; break;
        }
    }
    closedir(stream);
    return ok;
}

bool qfli_driver_remove_tree(int parent, const char *name) {
    if (parent < 0 || name == NULL || !component_valid(name, strlen(name))) return false;
    struct stat status;
    if (fstatat(parent, name, &status, AT_SYMLINK_NOFOLLOW) != 0) return errno == ENOENT;
    if (!S_ISDIR(status.st_mode)) return unlinkat(parent, name, 0) == 0;
    const int directory = openat(parent, name,
                                 O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (directory < 0) return false;
    const bool ok = remove_directory_contents(directory);
    close(directory);
    return ok && unlinkat(parent, name, AT_REMOVEDIR) == 0;
}
