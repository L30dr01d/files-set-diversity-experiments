#include "lz.hpp"

#include <algorithm>
#include <cassert>
#include <iomanip>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

using namespace t5;

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--oracle") {
        std::string left;
        std::string right;
        unsigned trim;
        while (std::cin >> trim >> std::quoted(left) >> std::quoted(right)) {
            const auto words = phrases(left);
            const auto lhs = features(left, trim);
            const auto rhs = features(right, trim);
            std::cout << words.size();
            for (const auto& word : words) {
                std::cout << ' ' << word;
            }
            for (const auto& word : words) {
                const auto prefix = std::string_view(word).substr(
                    0, word.size() - std::min(word.size(), std::size_t(trim)));
                std::cout << ' ' << lhs.count(prefix);
            }
            std::cout << ' ' << lhs.total << ' ' << lhs.keys.size()
                      << ' ' << std::setprecision(17) << distance(lhs, rhs) << '\n';
        }
        return 0;
    }

    assert(hex_encode("\xaf") == "af");
    assert(hex_encode(std::string_view("\x00\x1c\xff", 3)) == "001cff");
    assert((phrases("0101") == std::vector<std::string>{"0","1","01"}));
    assert((phrases("0000") == std::vector<std::string>{"0","00"}));
    assert((phrases("010") == std::vector<std::string>{"0","1"}));
    assert(features("0101", 1).count("") == 2);
    assert(features("0101", 1).count("0") == 1);
    assert(features("0101", 1).count("1") == 0);
    assert(features("0101", 2).count("") == 3);
    assert(distance(features("00", 0), features("11", 0)) == 1.0);
    assert(distance(features("", 0), features("", 0)) == 0.0);
    assert(distance(features("0101", 2), features("0101", 2)) == 0.0);

    // The sorted keys 1, 2 and 3 stand for a, b and c.
    const std::uint64_t left_keys[] = {1, 2};
    const std::uint32_t left_counts[] = {2, 1};
    const std::uint64_t right_keys[] = {1, 3};
    const std::uint32_t right_counts[] = {1, 1};
    assert(distance(FeatureView{left_keys, left_counts, 3},
                    FeatureView{right_keys, right_counts, 2}) == 0.75);

    const auto set = features("0101", 0);
    assert(set.counts.empty());
    assert(set.count("01") == 1);
    assert(set.count("00") == 0);
}
