/* Read only the actual interpreter of a stopped, owned tracee. No dlopen,
 * symbol lookup in the observer process, or guessed SDK symbol addresses. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "load_observer.h"
#if defined(GATE_D_LOAD_OBSERVER_TEST_SEAM)
#include "load_observer_seam.h"
#endif
#include <stdio.h>
#include <string.h>

#if defined(__x86_64__)
#include "../android-toolchain-driver-sha256.h"
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdlib.h>
#include <sys/ptrace.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define FILE_CAP (64u * 1024u * 1024u)
#define MAP_ROW_CAP 4608u
#define STRING_CAP (8u * 1024u * 1024u)
#define NOTE_CAP (1024u * 1024u)
#define SYMBOL_CAP 262144u
#define PHDR_CAP 128u
#define SHDR_CAP 4096u
#define MAP_CAP 65536u

typedef struct {
    uint64_t start, end, offset, inode;
    unsigned device_major, device_minor;
    char permissions[5], path[4096];
} mapping;

static bool fail(char error[160], const char *message) {
    (void)snprintf(error, 160, "loader-resolve:%s", message);
    return false;
}
static bool range(uint64_t offset, uint64_t count, uint64_t size) {
    return offset <= size && count <= size - offset;
}
static bool read_at(int fd, uint64_t offset, void *output, size_t length) {
    unsigned char *bytes = output;
    size_t done = 0;
    while (done < length) {
        const ssize_t count = pread(fd, bytes + done, length - done, (off_t)(offset + done));
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return false;
        done += (size_t)count;
    }
    return true;
}
static bool interpreter_base(pid_t tid, uint64_t *base) {
    char path[80];
    (void)snprintf(path, sizeof(path), "/proc/%ld/auxv", (long)tid);
    FILE *file = fopen(path, "re");
    if (file == NULL) return false;
    unsigned found = 0; bool ended = false;
    for (unsigned i = 0; i < 256u; ++i) {
        Elf64_auxv_t row;
        if (fread(&row, sizeof(row), 1, file) != 1) break;
        if (row.a_type == AT_BASE) { *base = row.a_un.a_val; ++found; }
        if (row.a_type == AT_NULL) { ended = true; break; }
    }
    const bool ok = !ferror(file) && ended && found == 1u && *base != 0;
    fclose(file); return ok;
}
/* Read a variable-width hexadecimal token without crossing its field bound. */
static const char *parse_hex_token(const char *cursor, const char *end,
                                  uint64_t *value) {
    uint64_t result = 0; unsigned digits = 0;
    while (cursor < end) {
        const unsigned char digit = (unsigned char)*cursor;
        unsigned nibble;
        if (digit >= '0' && digit <= '9') nibble = digit - '0';
        else if (digit >= 'a' && digit <= 'f') nibble = digit - 'a' + 10u;
        else if (digit >= 'A' && digit <= 'F') nibble = digit - 'A' + 10u;
        else break;
        if (digits == 16u) return NULL;
        result = result * 16u + nibble; ++cursor; ++digits;
    }
    if (digits == 0) return NULL;
    *value = result; return cursor;
}
static const char *parse_decimal_token(const char *cursor, const char *end,
                                       uint64_t *value) {
    uint64_t result = 0; unsigned digits = 0;
    while (cursor < end && *cursor >= '0' && *cursor <= '9') {
        const uint64_t digit = (uint64_t)(*cursor - '0');
        if (result > (UINT64_MAX - digit) / 10u) return NULL;
        result = result * 10u + digit; ++cursor; ++digits;
    }
    if (digits == 0) return NULL;
    *value = result; return cursor;
}
static const char *require_spaces(const char *cursor, const char *end) {
    if (cursor == end || *cursor != ' ') return NULL;
    do { ++cursor; } while (cursor < end && *cursor == ' ');
    return cursor;
}
/* Parse one complete kernel maps row from explicit bytes. Hex and decimal
 * fields accept their natural variable widths. The permissions occupy the
 * exact four-column field. Spaces after the inode align the optional pathname;
 * the pathname itself, including embedded and trailing spaces, is retained. */
static bool parse_map_row(const char *line, size_t length, mapping *row) {
    if (line == NULL || row == NULL || length < 2u || length >= MAP_ROW_CAP ||
        line[length - 1u] != '\n' ||
        memchr(line, '\0', length) != NULL || memchr(line, '\n', length - 1u) != NULL)
        return false;
    const char *cursor = line, *end = line + length - 1u;
    memset(row, 0, sizeof(*row));
    if ((cursor = parse_hex_token(cursor, end, &row->start)) == NULL || cursor == end || *cursor++ != '-')
        return false;
    if ((cursor = parse_hex_token(cursor, end, &row->end)) == NULL ||
        (cursor = require_spaces(cursor, end)) == NULL)
        return false;
    if (end - cursor < 4 ||
        !((cursor[0] == 'r' || cursor[0] == '-') &&
          (cursor[1] == 'w' || cursor[1] == '-') &&
          (cursor[2] == 'x' || cursor[2] == '-') &&
          (cursor[3] == 'p' || cursor[3] == 's')))
        return false;
    memcpy(row->permissions, cursor, 4u); row->permissions[4] = '\0'; cursor += 4;
    cursor = require_spaces(cursor, end);
    if (cursor == NULL || (cursor = parse_hex_token(cursor, end, &row->offset)) == NULL ||
        (cursor = require_spaces(cursor, end)) == NULL)
        return false;
    uint64_t major, minor;
    if ((cursor = parse_hex_token(cursor, end, &major)) == NULL || cursor == end || *cursor++ != ':')
        return false;
    if ((cursor = parse_hex_token(cursor, end, &minor)) == NULL ||
        (cursor = require_spaces(cursor, end)) == NULL || major > UINT32_MAX || minor > UINT32_MAX)
        return false;
    /* The mandatory device/inode separator also consumes column padding.
     * An anonymous mapping can end at the inode or after alignment spaces. */
    if ((cursor = parse_decimal_token(cursor, end, &row->inode)) == NULL ||
        row->end <= row->start)
        return false;
    row->device_major = (unsigned)major; row->device_minor = (unsigned)minor;
    if (cursor < end) {
        cursor = require_spaces(cursor, end);
        if (cursor == NULL) return false;
        const size_t path_length = (size_t)(end - cursor);
        if (path_length >= sizeof(row->path)) return false;
        memcpy(row->path, cursor, path_length);
    }
    return true;
}
/* Require one actual mapping at address, not a path guessed from API. */
static bool mapping_at(pid_t tid, uint64_t address, mapping *result) {
    char path[80], line[MAP_ROW_CAP];
    (void)snprintf(path, sizeof(path), "/proc/%ld/maps", (long)tid);
    FILE *file = fopen(path, "re");
    if (file == NULL) return false;
    unsigned matches = 0, count = 0; bool ok = true;
    for (;;) {
        size_t length = 0; int ch;
        while (length < sizeof(line) && (ch = fgetc(file)) != EOF) {
            line[length++] = (char)ch;
            if (ch == '\n') break;
        }
        if (length == 0 && feof(file)) break;
        mapping row;
        if (++count > MAP_CAP || length == 0 || length == sizeof(line) ||
            !parse_map_row(line, length, &row)) {
            ok = false; break;
        }
        if (row.start <= address && address < row.end) { *result = row; ++matches; }
    }
    ok = ok && !ferror(file) && matches == 1u;
    fclose(file); return ok;
}
/* A full match against the canonical platform interpreter roots. */
static bool canonical_linker_path(const char *path) {
    static const char system[] = "/system/bin/linker64";
    static const char apex[] = "/apex/com.android.runtime";
    static const char tail[] = "/bin/linker64";
    for (size_t i = 0; i < sizeof(system); ++i) {
        if (path[i] != system[i]) break;
        if (i + 1u == sizeof(system)) return true;
    }
    size_t prefix = 0;
    while (apex[prefix] != '\0' && path[prefix] == apex[prefix]) ++prefix;
    if (prefix != sizeof(apex) - 1u) return false;
    const char *cursor = path + prefix;
    if (*cursor == '@') {
        ++cursor;
        if (*cursor < '0' || *cursor > '9') return false;
        do { ++cursor; } while (*cursor >= '0' && *cursor <= '9');
    }
    for (size_t i = 0; i < sizeof(tail); ++i)
        if (cursor[i] != tail[i]) return false;
    return true;
}
static int loader_symbol_slot(const char *strings, size_t capacity, size_t offset) {
    static const char target0[] = "__loader_dlopen";
    static const char target1[] = "__loader_android_dlopen_ext";
    if (strings == NULL || offset >= capacity) return -1;
    const size_t remaining = capacity - offset;
    if (sizeof(target0) <= remaining && memcmp(strings + offset, target0, sizeof(target0)) == 0)
        return 0;
    if (sizeof(target1) <= remaining && memcmp(strings + offset, target1, sizeof(target1)) == 0)
        return 1;
    return -1;
}
static bool record_loader_symbol(unsigned matches[2], int slot) {
    if (slot < 0) return true;
    if (slot > 1) return false;
    return ++matches[slot] == 1u;
}
static bool same_file(const mapping *row, const struct stat *status) {
    return row->inode == (uint64_t)status->st_ino &&
        row->device_major == major(status->st_dev) && row->device_minor == minor(status->st_dev);
}
static bool same_stat(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino && a->st_size == b->st_size &&
        a->st_mode == b->st_mode && a->st_mtim.tv_sec == b->st_mtim.tv_sec &&
        a->st_mtim.tv_nsec == b->st_mtim.tv_nsec && a->st_ctim.tv_sec == b->st_ctim.tv_sec &&
        a->st_ctim.tv_nsec == b->st_ctim.tv_nsec;
}
static bool read_memory(pid_t tid, uint64_t address, unsigned char *out, size_t length) {
    size_t done = 0;
    while (done < length) {
        const uint64_t current = address + done;
        const uint64_t aligned = current & ~((uint64_t)sizeof(long) - 1u);
        const size_t skip = (size_t)(current - aligned);
        errno = 0;
        const long value = ptrace(PTRACE_PEEKDATA, tid, (void *)(uintptr_t)aligned, NULL);
        if (value == -1 && errno != 0) return false;
        size_t count = sizeof(value) - skip;
        if (count > length - done) count = length - done;
        memcpy(out + done, (const unsigned char *)&value + skip, count);
        done += count;
    }
    return true;
}
static bool build_id(int fd, const Elf64_Phdr *segments, size_t count, char output[129]) {
    unsigned found = 0;
    static const char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < count; ++i) {
        const Elf64_Phdr *p = &segments[i];
        if (p->p_type != PT_NOTE) continue;
        if (p->p_filesz > NOTE_CAP) return false;
        uint64_t cursor = 0;
        while (cursor < p->p_filesz) {
            Elf64_Nhdr note;
            if (!range(cursor, sizeof(note), p->p_filesz) ||
                !read_at(fd, p->p_offset + cursor, &note, sizeof(note))) return false;
            cursor += sizeof(note);
            const uint64_t name_bytes = ((uint64_t)note.n_namesz + 3u) & ~UINT64_C(3);
            const uint64_t value_bytes = ((uint64_t)note.n_descsz + 3u) & ~UINT64_C(3);
            if (!range(cursor, name_bytes, p->p_filesz) ||
                !range(cursor + name_bytes, value_bytes, p->p_filesz)) return false;
            char owner[4] = {0};
            if (note.n_namesz == sizeof(owner) &&
                !read_at(fd, p->p_offset + cursor, owner, sizeof(owner))) return false;
            if (note.n_type == NT_GNU_BUILD_ID && note.n_namesz == sizeof(owner) &&
                memcmp(owner, "GNU\0", sizeof(owner)) == 0) {
                unsigned char value[64];
                if (++found != 1u || note.n_descsz == 0 || note.n_descsz > sizeof(value) ||
                    !read_at(fd, p->p_offset + cursor + name_bytes, value, note.n_descsz)) return false;
                for (size_t n = 0; n < note.n_descsz; ++n) {
                    output[n * 2u] = hex[value[n] >> 4u];
                    output[n * 2u + 1u] = hex[value[n] & 15u];
                }
                output[note.n_descsz * 2u] = '\0';
            }
            cursor += name_bytes + value_bytes;
        }
    }
    return found == 1u;
}
static bool file_hash(int fd, uint64_t size, char output[65]) {
    qfli_driver_sha256 hash;
    qfli_driver_sha256_init(&hash);
    unsigned char bytes[65536], digest[32];
    for (uint64_t offset = 0; offset < size;) {
        const size_t count = size - offset < sizeof(bytes) ? (size_t)(size - offset) : sizeof(bytes);
        if (!read_at(fd, offset, bytes, count)) return false;
        qfli_driver_sha256_update(&hash, bytes, count); offset += count;
    }
    qfli_driver_sha256_final(&hash, digest); qfli_driver_sha256_hex(digest, output);
    return true;
}

bool gate_d_resolve_linker(pid_t tid, gate_d_linker *out, char error[160]) {
    memset(out, 0, sizeof(*out)); error[0] = '\0';
    gate_d_linker value = {0};
    mapping initial;
    if (tid <= 0 || !interpreter_base(tid, &value.load_bias) ||
        !mapping_at(tid, value.load_bias, &initial) || initial.start != value.load_bias ||
        initial.offset != 0 || initial.inode == 0)
        return fail(error, "interpreter-map-unavailable");
    /* The resolved map must name the interpreter itself. A non-canonical path,
     * including an app-owned linker64 or a deleted or renamed file, fails here
     * before any read, so no custom interpreter can supply guarded entries. */
    if (!canonical_linker_path(initial.path)) return fail(error, "unexpected-interpreter");
    const int fd = open(initial.path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return fail(error, "interpreter-open");
    struct stat before, after;
    Elf64_Ehdr header;
    Elf64_Phdr segments[PHDR_CAP];
    Elf64_Shdr *sections = NULL;
    char *strings = NULL;
    const char *problem = "interpreter-file-identity";
    if (fstat(fd, &before) != 0 || !S_ISREG(before.st_mode) || before.st_size <= 0 ||
        (uint64_t)before.st_size > FILE_CAP || !same_file(&initial, &before)) goto done;
    value.size = (uint64_t)before.st_size;
    value.inode = (uint64_t)before.st_ino;
    value.device_major = (uint32_t)major(before.st_dev);
    value.device_minor = (uint32_t)minor(before.st_dev);
    memcpy(value.path, initial.path, sizeof(value.path));
    problem = "elf-header";
    if (!range(0, sizeof(header), value.size) || !read_at(fd, 0, &header, sizeof(header)) ||
        memcmp(header.e_ident, ELFMAG, SELFMAG) != 0 || header.e_ident[EI_CLASS] != ELFCLASS64 ||
        header.e_ident[EI_DATA] != ELFDATA2LSB || header.e_ident[EI_VERSION] != EV_CURRENT ||
        header.e_version != EV_CURRENT || header.e_machine != EM_X86_64 || header.e_type != ET_DYN ||
        header.e_ehsize != sizeof(header) || header.e_phentsize != sizeof(Elf64_Phdr) ||
        header.e_phnum == 0 || header.e_phnum > PHDR_CAP ||
        !range(header.e_phoff, (uint64_t)header.e_phnum * sizeof(Elf64_Phdr), value.size) ||
        !read_at(fd, header.e_phoff, segments, (size_t)header.e_phnum * sizeof(Elf64_Phdr))) goto done;
    bool zero_load = false;
    for (size_t i = 0; i < header.e_phnum; ++i) {
        const Elf64_Phdr *p = &segments[i];
        if (!range(p->p_offset, p->p_filesz, value.size) || p->p_filesz > p->p_memsz ||
            p->p_vaddr > UINT64_MAX - p->p_memsz) goto done;
        if (p->p_type == PT_LOAD && p->p_offset == 0 && p->p_vaddr == 0) zero_load = true;
    }
    if (!zero_load) goto done;
    problem = "build-id-unavailable";
    if (!build_id(fd, segments, header.e_phnum, value.build_id)) goto done;
    problem = "dynamic-symbol-sections-unavailable";
    if (header.e_shentsize != sizeof(Elf64_Shdr) || header.e_shnum == 0 || header.e_shnum > SHDR_CAP ||
        !range(header.e_shoff, (uint64_t)header.e_shnum * sizeof(Elf64_Shdr), value.size)) goto done;
    sections = malloc((size_t)header.e_shnum * sizeof(*sections));
    if (sections == NULL || !read_at(fd, header.e_shoff, sections, (size_t)header.e_shnum * sizeof(*sections))) goto done;
    const Elf64_Shdr *symbols = NULL;
    for (size_t i = 0; i < header.e_shnum; ++i) {
        if (sections[i].sh_type != SHT_DYNSYM) continue;
        if (symbols != NULL) goto done;
        symbols = &sections[i];
    }
    if (symbols == NULL || symbols->sh_entsize != sizeof(Elf64_Sym) || symbols->sh_size == 0 ||
        symbols->sh_size % sizeof(Elf64_Sym) != 0 || symbols->sh_size / sizeof(Elf64_Sym) > SYMBOL_CAP ||
        !range(symbols->sh_offset, symbols->sh_size, value.size) || symbols->sh_link >= header.e_shnum) goto done;
    const Elf64_Shdr *names = &sections[symbols->sh_link];
    if (names->sh_type != SHT_STRTAB || names->sh_size < 2u || names->sh_size > STRING_CAP ||
        !range(names->sh_offset, names->sh_size, value.size)) goto done;
    strings = malloc((size_t)names->sh_size);
    if (strings == NULL || !read_at(fd, names->sh_offset, strings, (size_t)names->sh_size)) goto done;
    const size_t name_capacity = (size_t)names->sh_size;
    unsigned matches[2] = {0, 0};
    uint64_t file_offsets[2] = {0, 0};
    size_t entry_lengths[2] = {0, 0};
    problem = "loader-export-unavailable-or-ambiguous";
    /* A final NUL bounds every in-range entry. Candidate lookup compares only
     * the two fixed export names, including their NUL, at each symbol offset. */
    if (strings[name_capacity - 1u] != '\0') goto done;
    for (uint64_t n = 0; n < symbols->sh_size / sizeof(Elf64_Sym); ++n) {
        Elf64_Sym symbol;
        if (!read_at(fd, symbols->sh_offset + n * sizeof(symbol), &symbol, sizeof(symbol)) ||
            symbol.st_name >= names->sh_size) goto done;
        const int slot = loader_symbol_slot(strings, name_capacity, (size_t)symbol.st_name);
        if (slot < 0) continue;
        if (!record_loader_symbol(matches, slot) || symbol.st_shndx == SHN_UNDEF ||
            symbol.st_shndx >= header.e_shnum || ELF64_ST_TYPE(symbol.st_info) != STT_FUNC ||
            ELF64_ST_BIND(symbol.st_info) != STB_GLOBAL ||
            ELF64_ST_VISIBILITY(symbol.st_other) != STV_DEFAULT || symbol.st_size == 0 ||
            symbol.st_value > UINT64_MAX - value.load_bias) goto done;
        entry_lengths[slot] = symbol.st_size < 16u ? (size_t)symbol.st_size : 16u;
        unsigned executable = 0;
        for (size_t i = 0; i < header.e_phnum; ++i) {
            const Elf64_Phdr *p = &segments[i];
            if (p->p_type != PT_LOAD || !(p->p_flags & PF_X) || symbol.st_value < p->p_vaddr ||
                !range(symbol.st_value - p->p_vaddr, entry_lengths[slot], p->p_filesz)) continue;
            file_offsets[slot] = p->p_offset + symbol.st_value - p->p_vaddr; ++executable;
        }
        if (executable != 1u) goto done;
        value.addresses[slot] = value.load_bias + symbol.st_value;
    }
    if (matches[0] != 1u || matches[1] != 1u || value.addresses[0] == value.addresses[1]) goto done;
    problem = "loader-entry-memory-identity";
    for (unsigned slot = 0; slot < 2u; ++slot) {
        mapping code;
        unsigned char expected[16], observed[16];
        if (!mapping_at(tid, value.addresses[slot], &code) || !same_file(&code, &before) ||
            strcmp(code.path, initial.path) != 0 || code.permissions[2] != 'x' ||
            !range(value.addresses[slot] - code.start, entry_lengths[slot], code.end - code.start) ||
            code.offset > UINT64_MAX - (value.addresses[slot] - code.start) ||
            code.offset + value.addresses[slot] - code.start != file_offsets[slot] ||
            !read_at(fd, file_offsets[slot], expected, entry_lengths[slot]) ||
            !read_memory(tid, value.addresses[slot], observed, entry_lengths[slot]) ||
            memcmp(expected, observed, entry_lengths[slot]) != 0) goto done;
    }
    problem = "interpreter-hash-or-final-identity";
    uint64_t final_base = 0;
    mapping final_map;
    if (!file_hash(fd, value.size, value.sha256) || fstat(fd, &after) != 0 || !same_stat(&before, &after) ||
        !interpreter_base(tid, &final_base) || final_base != value.load_bias ||
        !mapping_at(tid, value.load_bias, &final_map) || !same_file(&final_map, &before) ||
        final_map.start != initial.start || final_map.offset != initial.offset ||
        strcmp(final_map.path, initial.path) != 0) goto done;
    problem = NULL;
done:
    free(strings); free(sections); close(fd);
    if (problem != NULL) return fail(error, problem);
    *out = value; return true;
}
#if defined(GATE_D_LOAD_OBSERVER_TEST_SEAM)
/* Hosted-test seam. build.sh and the hosted source compile never define
 * GATE_D_LOAD_OBSERVER_TEST_SEAM, so the diagnostic PIE contains none of it. */
int gate_d_map_row_parse(const char *line, size_t length, gate_d_map_row *row) {
    if (row == NULL) return 0;
    mapping parsed;
    if (!parse_map_row(line, length, &parsed)) return 0;
    memset(row, 0, sizeof(*row));
    row->start = parsed.start; row->end = parsed.end; row->offset = parsed.offset;
    row->inode = parsed.inode; row->device_major = parsed.device_major;
    row->device_minor = parsed.device_minor;
    row->file_backed = parsed.path[0] == '/' && strstr(parsed.path, " (deleted)") == NULL;
    memcpy(row->permissions, parsed.permissions, sizeof(row->permissions));
    memcpy(row->path, parsed.path, sizeof(row->path));
    return 1;
}
bool gate_d_canonical_linker_path(const char *path) {
    return path != NULL && canonical_linker_path(path);
}
int gate_d_loader_symbol_slot(const char *strings, size_t capacity, size_t offset) {
    return loader_symbol_slot(strings, capacity, offset);
}
int gate_d_loader_symbol_observe(unsigned matches[2], const char *strings,
                                 size_t capacity, size_t offset) {
    return record_loader_symbol(matches, loader_symbol_slot(strings, capacity, offset)) ? 1 : 0;
}
#endif
#else
bool gate_d_resolve_linker(pid_t tid, gate_d_linker *out, char error[160]) {
    (void)tid; memset(out, 0, sizeof(*out));
    (void)snprintf(error, 160, "loader-resolve:architecture-unsupported");
    return false;
}
#endif
