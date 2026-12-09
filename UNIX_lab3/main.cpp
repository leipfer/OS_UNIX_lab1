#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <openssl/evp.h>
#include <sstream>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace fs = std::filesystem;

std::string calculateSha1(const fs::path& filePath) {
    std::ifstream file(filePath, std::ios::binary);
    if (!file.is_open()) {
        return "";
    }

    EVP_MD_CTX* ctx = EVP_MD_CTX_new();
    if (!ctx) {
        return "";
    }

    EVP_DigestInit_ex(ctx, EVP_sha1(), nullptr);

    char buffer[4096];
    while (file.read(buffer, sizeof(buffer)) || file.gcount() > 0) {
        EVP_DigestUpdate(ctx, buffer, static_cast<size_t>(file.gcount()));
    }

    unsigned char hash[EVP_MAX_MD_SIZE];
    unsigned int hashLen = 0;
    EVP_DigestFinal_ex(ctx, hash, &hashLen);
    EVP_MD_CTX_free(ctx);

    std::ostringstream oss;
    oss << std::hex << std::setfill('0');
    for (unsigned int i = 0; i < hashLen; ++i) {
        oss << std::setw(2) << static_cast<int>(hash[i]);
    }
    return oss.str();
}

int main(int argc, char* argv[]) {
    if (argc < 2) {
        std::cerr << "Using: " << argv[0] << " <catalog_path>\n";
        return 1;
    }

    fs::path rootDir = argv[1];
    if (!fs::exists(rootDir) || !fs::is_directory(rootDir)) {
        std::cerr << "Error: The specified path is not an existing directory..\n";
        return 1;
    }

    std::vector<fs::path> files;
    for (const auto& entry : fs::recursive_directory_iterator(rootDir)) {
        if (entry.is_regular_file()) {
            files.push_back(entry.path());
        }
    }

    std::cout << "Files found: " << files.size() << "\n";

    std::vector<std::pair<fs::path, std::string>> fileHashes;
    for (const auto& filePath : files) {
        std::string hash = calculateSha1(filePath);
        if (hash.empty()) {
            std::cerr << "Unable to read file: " << filePath << "\n";
            continue;
        }
        fileHashes.push_back({filePath, hash});
        std::cout << hash << "  " << filePath << "\n";
    }

    std::unordered_map<std::string, fs::path> uniqueFiles;
    for (const auto& item : fileHashes) {
        const fs::path& currentPath = item.first;
        const std::string& hash = item.second;

        auto it = uniqueFiles.find(hash);
        if (it == uniqueFiles.end()) {
            uniqueFiles[hash] = currentPath;
        } else {
            const fs::path& originalPath = it->second;
            try {
                fs::remove(currentPath);
                fs::create_hard_link(originalPath, currentPath);
                std::cout << "Replaced with hard link: " << currentPath
                          << " -> " << originalPath << "\n";
            } catch (const fs::filesystem_error& e) {
                std::cerr << "Error replacing file " << currentPath
                          << ": " << e.what() << "\n";
            }
        }
    }

    return 0;
}
