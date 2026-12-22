#pragma once
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>
#include <system_error>
using String = std::string;

// Host simulation of the string subset of Arduino-ESP32 Preferences.
class Preferences {
    std::filesystem::path dir;
    bool readonly = true;
    static bool valid(const std::string &s) {
        return !s.empty() && s.size() <= 15 &&
            s.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") == String::npos;
    }
public:
    bool begin(const char *ns, bool readOnly=false) {
        end();
        auto base = std::getenv("TAB5_APP_DIR");
        if (!base || !valid(ns)) return false;
        auto path = std::filesystem::u8path(base) / ("ns-" + String(ns));
        std::error_code ec;
        if (!readOnly) std::filesystem::create_directories(path, ec);
        if (ec || !std::filesystem::is_directory(path, ec)) return false;
        dir = path;
        readonly = readOnly;
        return true;
    }
    void end() { dir.clear(); readonly = true; }
    String getString(const char *key, String fallback="") const {
        if (dir.empty() || !valid(key)) return fallback;
        std::ifstream f(dir / ("k-" + String(key)), std::ios::binary);
        if (!f) return fallback;
        return String(std::istreambuf_iterator<char>(f), {});
    }
    size_t putString(const char *key, const String &value) {
        if (readonly || !valid(key)) return 0;
        std::ofstream f(dir / ("k-" + String(key)), std::ios::binary);
        f << value;
        f.close();
        return f ? value.size() : 0;
    }
    bool remove(const char *key) {
        std::error_code ec;
        return !readonly && valid(key) && std::filesystem::remove(dir / ("k-" + String(key)), ec);
    }
};
