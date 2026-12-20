#include "lz.hpp"

#include <algorithm>
#include <functional>
#include <limits>
#include <stdexcept>
#include <unordered_set>

namespace t5 {
namespace {

static_assert(std::numeric_limits<std::size_t>::digits == 64,
              "t5 requires 64-bit std::string hashes");

std::uint64_t hash_word(std::string_view word) {
    return std::hash<std::string>{}(std::string(word));
}

template <typename Emit>
void for_each_phrase(std::string_view hex, Emit emit) {
    // All dictionary entries are slices of the input, compared by exact contents.
    std::unordered_set<std::string_view> dictionary;
    std::size_t start = 0;
    for (std::size_t end = 0; end < hex.size(); ++end) {
        const auto candidate = hex.substr(start, end - start + 1);
        if (dictionary.insert(candidate).second) {
            emit(candidate);
            start = end + 1;
        }
    }
}

}  // namespace

std::string hex_encode(std::string_view bytes) {
    constexpr std::string_view digits = "0123456789abcdef";
    std::string hex;
    if (bytes.size() > hex.max_size() / 2) {
        throw std::length_error("t5 hex input is too large");
    }
    hex.reserve(bytes.size() * 2);
    for (const unsigned char byte : bytes) {
        hex.push_back(digits[byte >> 4]);
        hex.push_back(digits[byte & 0x0f]);
    }
    return hex;
}

std::vector<std::string> phrases(std::string_view hex) {
    std::vector<std::string> words;
    for_each_phrase(hex, [&words](std::string_view word) {
        words.emplace_back(word);
    });
    return words;
}

Feature features(std::string_view hex, unsigned trim) {
    if (trim > 2) {
        throw std::invalid_argument("t5 trim must be 0, 1 or 2");
    }

    std::vector<std::uint64_t> hashes;
    for_each_phrase(hex, [&hashes, trim](std::string_view word) {
        word.remove_suffix(std::min(word.size(), std::size_t(trim)));
        hashes.push_back(hash_word(word));
    });
    std::sort(hashes.begin(), hashes.end());

    Feature result;
    if (trim == 0) {
        hashes.erase(std::unique(hashes.begin(), hashes.end()), hashes.end());
        result.total = hashes.size();
        result.keys.swap(hashes);
        return result;
    }

    result.total = hashes.size();
    auto first = hashes.begin();
    while (first != hashes.end()) {
        const auto last = std::find_if(first + 1, hashes.end(), [key = *first](auto hash) {
            return key != hash;
        });
        const auto count = static_cast<std::uint64_t>(last - first);
        if (count > std::numeric_limits<std::uint32_t>::max()) {
            throw std::overflow_error("t5 feature multiplicity exceeds uint32_t");
        }
        result.keys.push_back(*first);
        result.counts.push_back(static_cast<std::uint32_t>(count));
        first = last;
    }
    return result;
}

FeatureView Feature::view() const {
    return {keys, counts, total};
}

std::uint32_t Feature::count(std::string_view word) const {
    const auto key = hash_word(word);
    const auto position = std::lower_bound(keys.begin(), keys.end(), key);
    if (position == keys.end() || *position != key) {
        return 0;
    }
    return counts.empty() ? 1 : counts[position - keys.begin()];
}

double distance(FeatureView left, FeatureView right) {
    std::uint64_t intersection = 0;
    std::size_t i = 0;
    std::size_t j = 0;
    const bool left_unit = left.counts.empty();
    const bool right_unit = right.counts.empty();
    while (i < left.keys.size() && j < right.keys.size()) {
        if (left.keys[i] < right.keys[j]) {
            ++i;
        } else if (right.keys[j] < left.keys[i]) {
            ++j;
        } else {
            const auto left_count = left_unit ? 1 : left.counts[i];
            const auto right_count = right_unit ? 1 : right.counts[j];
            intersection += std::min(left_count, right_count);
            ++i;
            ++j;
        }
    }

    const auto union_size = (left.total - intersection) + right.total;
    if (union_size == 0) {
        return 0.0;
    }
    return 1.0 - static_cast<double>(intersection) / static_cast<double>(union_size);
}

double distance(const Feature& left, const Feature& right) {
    return distance(left.view(), right.view());
}

}  // namespace t5
