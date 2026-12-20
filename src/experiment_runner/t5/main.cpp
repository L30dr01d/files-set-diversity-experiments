#include "lz.hpp"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <system_error>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
using Seconds = std::chrono::duration<double>;

void system_failure(const char* operation) {
    throw std::system_error(errno, std::generic_category(), operation);
}

t5::Feature prepare(const std::string& path, unsigned trim) {
    std::ifstream input;
    input.exceptions(std::ios::badbit | std::ios::failbit);
    input.open(path, std::ios::binary | std::ios::ate);
    std::string bytes(input.tellg(), '\0');
    input.seekg(0);
    input.read(bytes.data(), bytes.size());
    return t5::features(t5::hex_encode(bytes), trim);
}

// Each record starts at an eight-byte boundary. Even empty records occupy space.
struct Record {
    std::size_t begin, end, keys, counts;
    std::uint64_t total;
};

Record append(std::ofstream& file, const t5::Feature& feature) {
    const auto view = feature.view();
    const auto begin = static_cast<std::size_t>(file.tellp());
    const auto size = view.keys.size_bytes() + view.counts.size_bytes();
    const auto padding = size == 0 ? 8 : (8 - size % 8) % 8;
    if (std::filesystem::space(".").available < size + padding)
        throw std::runtime_error("insufficient free disk for t5 features");
    for (auto bytes : {std::as_bytes(view.keys), std::as_bytes(view.counts)}) {
        if (!bytes.empty())
            file.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    }
    const std::uint64_t zero = 0;
    file.write(reinterpret_cast<const char*>(&zero), padding);
    return {begin, begin + size + padding, view.keys.size(), view.counts.size(), view.total};
}

class Window {
    std::size_t offset, length;
    void* data;

public:
    Window(int fd, std::size_t begin, std::size_t end) {
        const auto page = sysconf(_SC_PAGESIZE);
        if (page <= 0) throw std::runtime_error("invalid system page size");
        offset = begin - begin % page;
        length = end - offset;
        data = mmap(nullptr, length, PROT_READ, MAP_SHARED, fd, offset);
        if (data == MAP_FAILED) system_failure("map t5 references");
    }
    Window(const Window&) = delete;
    Window& operator=(const Window&) = delete;
    ~Window() { munmap(data, length); }

    t5::FeatureView view(const Record& record) const {
        auto start = static_cast<const char*>(data) + (record.begin - offset);
        auto keys = reinterpret_cast<const std::uint64_t*>(start);
        auto counts = reinterpret_cast<const std::uint32_t*>(keys + record.keys);
        return {{keys, record.keys}, {counts, record.counts}, record.total};
    }
};

struct Winner {
    std::size_t reference = 0, comparisons = 0;
    double score = std::numeric_limits<double>::infinity();
};

Winner nearest(t5::FeatureView query, const std::vector<Record>& references,
               int fd, std::size_t window_bytes) {
    Winner winner;
    std::size_t first = 0;
    while (first < references.size()) {
        const auto begin = references[first].begin;
        auto next = first + 1;
        while (next < references.size() && references[next].begin - begin < window_bytes)
            ++next;
        Window window(fd, begin, references[next - 1].end);
        for (auto i = first; i < next; ++i) {
            const double score = t5::distance(query, window.view(references[i]));
            ++winner.comparisons;
            if (!std::isfinite(score)) throw std::runtime_error("nonfinite distance");
            if (score < winner.score) {
                winner.score = score;
                winner.reference = i;
            }
        }
        first = next;
    }
    return winner;
}
}  // namespace

int main(int argc, char** argv) try {
    if (argc != 6) throw std::invalid_argument("expected trim queries workers window memory");
    const auto trim = std::stoul(argv[1]);
    const auto count = std::stoul(argv[2]);
    const auto workers = std::stoul(argv[3]);
    const auto window = std::stoul(argv[4]);
#ifdef __linux__
    const auto cap = std::stoull(argv[5]);
    const rlimit limit{static_cast<rlim_t>(cap), static_cast<rlim_t>(cap)};
    if (setrlimit(RLIMIT_AS, &limit)) system_failure("limit t5 address space");
#endif
    std::vector<std::string> paths;
    for (std::string path; std::getline(std::cin, path, '\0');)
        paths.push_back(path);
    if (!count || count >= paths.size() || !workers || !window || trim > 2)
        throw std::invalid_argument("invalid t5 trial dimensions");

    std::vector<t5::Feature> queries;
    std::vector<Record> references;
    const auto start = Clock::now();
    for (std::size_t i = 0; i < count; ++i)
        queries.push_back(prepare(paths[i], trim));
    std::ofstream file;
    file.exceptions(std::ios::badbit | std::ios::failbit);
    file.open("features", std::ios::binary);
    for (auto i = count; i < paths.size(); ++i)
        references.push_back(append(file, prepare(paths[i], trim)));
    file.close();
    const int fd = open("features", O_RDONLY);
    if (fd < 0) system_failure("open t5 references");
    const Seconds preprocessing = Clock::now() - start;
    std::cerr << "t5 preprocessing_s=" << preprocessing.count() << '\n';

    const auto search = Clock::now();
    std::vector<Winner> results(count);
    std::atomic_size_t next{0};
    std::vector<std::exception_ptr> errors(workers);
    {
        std::vector<std::jthread> threads;
        for (std::size_t worker = 0; worker < workers; ++worker) {
            threads.emplace_back([&, worker] {
                try {
                    for (auto q = next++; q < count; q = next++)
                        results[q] = nearest(queries[q].view(), references, fd, window);
                } catch (...) {
                    errors[worker] = std::current_exception();
                    next = count;
                }
            });
        }
    }
    const Seconds classification = Clock::now() - search;
    close(fd);
    for (const auto& error : errors)
        if (error) std::rethrow_exception(error);
    std::size_t comparisons = 0;
    for (const auto& result : results) comparisons += result.comparisons;
    std::cout << std::setprecision(std::numeric_limits<double>::max_digits10)
              << preprocessing.count() << ' ' << classification.count() << ' '
              << comparisons << '\n';
    for (std::size_t q = 0; q < count; ++q)
        std::cout << q << ' ' << results[q].reference << ' ' << results[q].score << '\n';
} catch (const std::exception& error) {
    std::cerr << "t5 trial (check input and scratch space): " << error.what() << '\n';
    return 1;
}
