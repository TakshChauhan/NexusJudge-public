// nj-run: run one program under limits as nj-runner and print one JSON object.
// See docs/ARCHITECTURE.md, contract 1. Must be started as root (via sudo).

#include "sandbox.hpp"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <pwd.h>
#include <string>
#include <string_view>
#include <sys/file.h>
#include <unistd.h>

namespace {

constexpr const char* kRunnerUser = "nj-runner";
constexpr const char* kLockPath = "/run/nj-run.lock";

std::string json_escape(std::string_view s) {
    std::string o;
    for (unsigned char c : s) {
        switch (c) {
            case '"': o += "\\\""; break;
            case '\\': o += "\\\\"; break;
            case '\n': o += "\\n"; break;
            case '\t': o += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof buf, "\\u%04x", c);
                    o += buf;
                } else {
                    o += static_cast<char>(c);
                }
        }
    }
    return o;
}

std::string null_or(int v) { return v < 0 ? "null" : std::to_string(v); }

int emit(const nj::Result& r) {
    std::string out = "{\"status\":\"" + r.status + "\",\"exit_code\":" + null_or(r.exit_code) +
                      ",\"signal\":" + null_or(r.signal) + ",\"cpu_ms\":" + std::to_string(r.cpu_ms) +
                      ",\"wall_ms\":" + std::to_string(r.wall_ms) +
                      ",\"max_rss_kb\":" + std::to_string(r.max_rss_kb);
    if (!r.error.empty()) out += ",\"error\":\"" + json_escape(r.error) + "\"";
    out += "}\n";
    std::fputs(out.c_str(), stdout);
    std::fflush(stdout);
    return r.status == "ENGINE_ERROR" ? 2 : 0;
}

int fail(const std::string& msg) {
    nj::Result r;
    r.status = "ENGINE_ERROR";
    r.error = msg;
    return emit(r);
}

bool parse_long(const char* s, long& out) {
    char* end = nullptr;
    errno = 0;
    long v = std::strtol(s, &end, 10);
    if (errno || end == s || *end || v <= 0) return false;
    out = v;
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    nj::Job job;
    long* numeric[] = {&job.limits.cpu_ms, &job.limits.wall_ms, &job.limits.mem_mb,
                       &job.limits.out_mb, &job.limits.procs};
    const char* numeric_names[] = {"--cpu-ms", "--wall-ms", "--mem-mb", "--out-mb", "--procs"};

    for (int i = 1; i < argc; ++i) {
        std::string_view flag = argv[i];
        if (i + 1 >= argc) return fail("missing value for " + std::string(flag));
        const char* val = argv[++i];
        if (flag == "--exe") job.exe = val;
        else if (flag == "--arg") job.args.emplace_back(val);
        else if (flag == "--stdin") job.stdin_path = val;
        else if (flag == "--stdout") job.stdout_path = val;
        else if (flag == "--stderr") job.stderr_path = val;
        else {
            bool matched = false;
            for (int k = 0; k < 5; ++k) {
                if (flag == numeric_names[k]) {
                    if (!parse_long(val, *numeric[k]))
                        return fail("bad value for " + std::string(flag) + ": " + val);
                    matched = true;
                }
            }
            if (!matched) return fail("unknown flag: " + std::string(flag));
        }
    }
    if (job.exe.empty() || job.stdin_path.empty() || job.stdout_path.empty() ||
        job.stderr_path.empty())
        return fail("required: --exe --stdin --stdout --stderr");
    for (int k = 0; k < 5; ++k)
        if (*numeric[k] == 0) return fail(std::string("required: ") + numeric_names[k]);
    // The executable is copied into the run's workdir; a relative path would resolve against our cwd.
    if (job.exe.front() != '/') return fail("--exe must be an absolute path");

    if (geteuid() != 0) return fail("nj-run must run as root (use sudo)");
    passwd* pw = getpwnam(kRunnerUser);
    if (!pw) return fail("user nj-runner does not exist");
    if (pw->pw_uid == 0) return fail("nj-runner must not be uid 0");

    // Cleanup kills every nj-runner process, so runs must not overlap.
    int lock = open(kLockPath, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (lock < 0 || flock(lock, LOCK_EX) != 0)
        return fail(std::string("lock ") + kLockPath + ": " + std::strerror(errno));

    return emit(nj::run(job, pw->pw_uid, pw->pw_gid));
}
