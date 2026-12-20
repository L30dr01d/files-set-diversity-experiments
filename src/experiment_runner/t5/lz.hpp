#ifndef T5_LZ_HPP
#define T5_LZ_HPP

#include <cstdint>
#include <span>
#include <string>
#include <string_view>
#include <vector>

namespace t5 {

// Keys are sorted and unique. Empty counts imply one occurrence per key.
// Otherwise counts has keys.size() positive entries. total must equal the
// sum of multiplicities (keys.size() when counts is empty).
struct FeatureView {
    std::span<const std::uint64_t> keys;
    std::span<const std::uint32_t> counts;
    std::uint64_t total = 0;
};

struct Feature {
    std::vector<std::uint64_t> keys;
    std::vector<std::uint32_t> counts;
    std::uint64_t total = 0;

    FeatureView view() const;
    std::uint32_t count(std::string_view word) const;
};

std::string hex_encode(std::string_view bytes);
std::vector<std::string> phrases(std::string_view hex);
Feature features(std::string_view hex, unsigned trim);
double distance(FeatureView left, FeatureView right);
double distance(const Feature& left, const Feature& right);

}  // namespace t5

#endif
