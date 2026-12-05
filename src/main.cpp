#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#else
#include <cerrno>
#include <cstring>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace fs = std::filesystem;

namespace {
constexpr char kDefaultUrl[] = "https://masked.love/";
constexpr std::size_t kMaxUrlLength = 2048;

bool valid_url(const std::string& url) {
    if (url.empty() || url.size() > kMaxUrlLength) return false;
    for (unsigned char ch : url) {
        if (ch < 0x20 || ch == 0x7f) return false;
    }
    return url.rfind("https://", 0) == 0 || url.rfind("http://", 0) == 0;
}

fs::path profile_directory() {
#ifdef _WIN32
    if (const char* local = std::getenv("LOCALAPPDATA"))
        return fs::path(local) / "MaskedLoveSession" / "BrowserProfile";
    if (const char* home = std::getenv("USERPROFILE"))
        return fs::path(home) / "AppData" / "Local" / "MaskedLoveSession" / "BrowserProfile";
    return fs::current_path() / "MaskedLoveSessionProfile";
#else
    if (const char* xdg = std::getenv("XDG_DATA_HOME"))
        return fs::path(xdg) / "masked-love-session" / "browser-profile";
    if (const char* home = std::getenv("HOME"))
        return fs::path(home) / ".local" / "share" / "masked-love-session" / "browser-profile";
    return fs::current_path() / ".masked-love-session-profile";
#endif
}

#ifdef _WIN32
std::wstring quote_windows_argument(const std::wstring& value) {
    std::wstring quoted = L"\"";
    unsigned int backslashes = 0;
    for (wchar_t ch : value) {
        if (ch == L'\\') {
            ++backslashes;
        } else if (ch == L'"') {
            quoted.append(backslashes * 2 + 1, L'\\');
            quoted += L'"';
            backslashes = 0;
        } else {
            quoted.append(backslashes, L'\\');
            backslashes = 0;
            quoted += ch;
        }
    }
    quoted.append(backslashes * 2, L'\\');
    quoted += L'"';
    return quoted;
}

std::wstring widen(const std::string& input) {
    if (input.empty()) return {};
    const int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input.data(),
                                          static_cast<int>(input.size()), nullptr, 0);
    if (count <= 0) throw std::runtime_error("URL must be valid UTF-8.");
    std::wstring output(static_cast<std::size_t>(count), L'\0');
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, input.data(),
                        static_cast<int>(input.size()), output.data(), count);
    return output;
}

std::vector<fs::path> browser_candidates() {
    std::vector<fs::path> paths;
    const char* variables[] = {"PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"};
    const fs::path suffixes[] = {
        fs::path("Google/Chrome/Application/chrome.exe"),
        fs::path("Microsoft/Edge/Application/msedge.exe")
    };
    for (const char* variable : variables) {
        if (const char* base = std::getenv(variable))
            for (const auto& suffix : suffixes) paths.emplace_back(fs::path(base) / suffix);
    }
    return paths;
}

bool launch_browser(const fs::path& profile, const std::wstring& url) {
    for (const auto& browser : browser_candidates()) {
        if (!fs::exists(browser)) continue;
        const std::wstring browser_w = browser.wstring();
        std::wstring command = quote_windows_argument(browser_w) + L" --user-data-dir=" +
            quote_windows_argument(profile.wstring()) + L" --no-first-run --new-window " +
            quote_windows_argument(url);
        std::vector<wchar_t> mutable_command(command.begin(), command.end());
        mutable_command.push_back(L'\0');
        STARTUPINFOW startup{};
        startup.cb = sizeof(startup);
        PROCESS_INFORMATION process{};
        if (CreateProcessW(browser_w.c_str(), mutable_command.data(), nullptr, nullptr, FALSE,
                           CREATE_NEW_PROCESS_GROUP, nullptr, nullptr, &startup, &process)) {
            CloseHandle(process.hThread);
            CloseHandle(process.hProcess);
            return true;
        }
    }
    std::wcerr << L"Chrome or Edge was not found. Install one, then run this again.\n";
    return false;
}
#else
bool launch_browser(const fs::path& profile, const std::string& url) {
    const std::vector<std::string> candidates = {
        "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"
    };
    for (const auto& browser : candidates) {
        const pid_t child = fork();
        if (child < 0) {
            std::cerr << "fork failed: " << std::strerror(errno) << '\n';
            return false;
        }
        if (child == 0) {
            const std::string profile_arg = "--user-data-dir=" + profile.string();
            execlp(browser.c_str(), browser.c_str(), profile_arg.c_str(), "--no-first-run",
                   "--new-window", url.c_str(), static_cast<char*>(nullptr));
            _exit(errno == ENOENT ? 127 : 126);
        }
        int status = 0;
        while (waitpid(child, &status, 0) < 0) {
            if (errno == EINTR) continue;
            std::cerr << "waitpid failed: " << std::strerror(errno) << '\n';
            return false;
        }
        if (WIFEXITED(status) && WEXITSTATUS(status) != 127) {
            if (WEXITSTATUS(status) != 0) {
                std::cerr << browser << " exited with status " << WEXITSTATUS(status) << '\n';
                return false;
            }
            return true;
        }
    }
    std::cerr << "No supported browser found. Install Chrome, Chromium, or Edge.\n";
    return false;
}
#endif
} // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t* argv[]) {
    try {
        std::string url = kDefaultUrl;
        if (argc > 2) {
            std::wcerr << L"Usage: masked-love-session.exe [https://site.example/]\n";
            return 2;
        }
        if (argc == 2) {
            const int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[1], -1,
                                                  nullptr, 0, nullptr, nullptr);
            if (bytes <= 0) throw std::runtime_error("URL must be valid UTF-16.");
            std::string converted(static_cast<std::size_t>(bytes), '\0');
            if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, argv[1], -1,
                                    converted.data(), bytes, nullptr, nullptr) <= 0)
                throw std::runtime_error("URL conversion failed.");
            converted.pop_back();
            url = std::move(converted);
        }
        if (!valid_url(url)) throw std::runtime_error("Use an http:// or https:// URL (maximum 2048 bytes).");
        const fs::path profile = profile_directory();
        fs::create_directories(profile);
        if (!launch_browser(profile, widen(url))) return 1;
        std::wcout << L"Browser profile: " << profile.wstring() << L"\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "Error: " << error.what() << '\n';
        return 2;
    }
}
#else
int main(int argc, char* argv[]) {
    if (argc > 2) {
        std::cerr << "Usage: masked-love-session [https://site.example/]\n";
        return 2;
    }
    const std::string url = argc == 2 ? argv[1] : kDefaultUrl;
    if (!valid_url(url)) {
        std::cerr << "Use an http:// or https:// URL (maximum 2048 bytes).\n";
        return 2;
    }
    try {
        const fs::path profile = profile_directory();
        fs::create_directories(profile);
        std::cout << "Browser profile: " << profile << '\n';
        return launch_browser(profile, url) ? 0 : 1;
    } catch (const fs::filesystem_error& error) {
        std::cerr << "Cannot create browser profile: " << error.what() << '\n';
        return 1;
    }
}
#endif
