/** @file @brief Shared identities and validation for literal RPC PSKs. */
#pragma once

#include <algorithm>
#include <boost/algorithm/string/classification.hpp>
#include <boost/algorithm/string/predicate.hpp>
#include <locale>
#include <string>

namespace UL3::RPCSecurity {

inline constexpr char AlertsIdentity[] = "ALERTS";
inline constexpr char Log2JSONIdentity[] = "LOG2JSON";

/** @brief Accept a non-placeholder literal PSK of 32..128 non-whitespace ASCII characters. */
inline bool isValidPSK(const std::string &psk)
{
    // The socket API consumes literal text; encoding and cipher selection belong to libMantids30.
    return psk.size() >= 32 && psk.size() <= 128 && !boost::starts_with(psk, "REPLACEME")
           && std::all_of(psk.begin(), psk.end(), boost::is_graph(std::locale::classic()));
}

} // namespace UL3::RPCSecurity
