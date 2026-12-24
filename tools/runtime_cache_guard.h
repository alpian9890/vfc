/* Native onefile preflight: validate the cache BEFORE loading executable code.
 * Included only in the pinned CI compiler's onefile bootstrap. */
#include <errno.h>
#include <fcntl.h>
#include <pwd.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static int vie_extract_lock = -1;
static int vie_runtime_lease = -1;
static mode_t vie_saved_umask;

static void vie_cache_fail(void) {
    const char *message = "vie: Cache runtime tidak aman/tidak dapat dibuka; periksa owner, permission, symlink, dan ruang disk di home user.\n";
    (void)write(STDERR_FILENO, message, strlen(message));
    _exit(14);
}

static void vie_lock(int fd, int operation) {
    int result;
    do { result = flock(fd, operation); } while (result < 0 && errno == EINTR);
    if (result < 0) vie_cache_fail();
}

static int vie_open_dir(int parent, const char *name, uid_t uid, int strict, int create) {
    if (!name[0] || !strcmp(name, ".") || !strcmp(name, "..")) vie_cache_fail();
    if (create && mkdirat(parent, name, 0700) < 0 && errno != EEXIST) vie_cache_fail();
    int fd = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    struct stat info;
    if (fd < 0 || fstat(fd, &info) < 0 || !S_ISDIR(info.st_mode)) vie_cache_fail();
    if (strict) {
        if (info.st_uid != uid || (info.st_mode & 0077)) vie_cache_fail();
    } else {
        if (info.st_uid != uid && info.st_uid != 0) vie_cache_fail();
        if ((info.st_mode & 0022) && !(info.st_uid == 0 && (info.st_mode & S_ISVTX))) vie_cache_fail();
    }
    return fd;
}

static int vie_open_lock(int parent, const char *name, uid_t uid) {
    int fd = openat(parent, name, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    struct stat info;
    if (fd < 0 || fstat(fd, &info) < 0 || !S_ISREG(info.st_mode) || info.st_uid != uid || (info.st_mode & 0077)) vie_cache_fail();
    return fd;
}

static void vie_prepare_runtime_cache(char *payload, size_t capacity) {
    uid_t uid = geteuid();
    struct passwd *user = getpwuid(uid);
    if (!user || !user->pw_dir || user->pw_dir[0] != '/') vie_cache_fail();
    const char *key = strrchr(_NUITKA_ONEFILE_TEMP_SPEC, '/');
    if (!key || !key[1]) vie_cache_fail();
    ++key;
    for (const char *p = key; *p; ++p) {
        if (!( (*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') || *p == '.' || *p == '-')) vie_cache_fail();
    }
    int size = snprintf(payload, capacity, "%s/.cache/viefaucet/runtime/%s", user->pw_dir, key);
    if (size < 0 || (size_t)size >= capacity) vie_cache_fail();
    char home[4096];
    if (strlen(user->pw_dir) >= sizeof(home)) vie_cache_fail();
    strcpy(home, user->pw_dir);
    int current = open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (current < 0) vie_cache_fail();
    char *save = NULL;
    for (char *part = strtok_r(home, "/", &save); part; part = strtok_r(NULL, "/", &save)) {
        int next = vie_open_dir(current, part, uid, 0, 0);
        close(current);
        current = next;
    }
    int next = vie_open_dir(current, ".cache", uid, 0, 1);
    close(current); current = next;
    struct stat cache_info;
    if (fstat(current, &cache_info) < 0 || cache_info.st_uid != uid || (cache_info.st_mode & 0022)) vie_cache_fail();
    next = vie_open_dir(current, "viefaucet", uid, 1, 1);
    close(current); current = next;
    next = vie_open_dir(current, "runtime", uid, 1, 1);
    close(current); current = next;
    int lifecycle = vie_open_lock(current, ".lifecycle.lock", uid);
    vie_lock(lifecycle, LOCK_EX);
    next = vie_open_dir(current, key, uid, 1, 1);
    close(current); current = next;
    vie_runtime_lease = vie_open_lock(current, ".use.lock", uid);
    vie_lock(vie_runtime_lease, LOCK_SH);
    vie_lock(lifecycle, LOCK_UN);
    close(lifecycle);
    vie_extract_lock = vie_open_lock(current, ".extract.lock", uid);
    close(current);
    vie_lock(vie_extract_lock, LOCK_EX);
    vie_saved_umask = umask(0077);
}

static void vie_finish_runtime_extraction(void) {
    (void)umask(vie_saved_umask);
    if (vie_extract_lock >= 0) {
        vie_lock(vie_extract_lock, LOCK_UN);
        close(vie_extract_lock);
        vie_extract_lock = -1;
    }
    /* The parent retains a shared lease until the child exits. */
}
