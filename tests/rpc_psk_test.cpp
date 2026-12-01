/** @file @brief Verify application validation of literal RPC PSKs. */
#include "rpc_psk.h"
#include <iostream>
#include <stdexcept>

namespace UL3::Tests {

/** @brief Fail verification in release builds as well as debug builds. */
static void require(bool condition, const char *message)
{
    if (!condition)
    {
        throw std::runtime_error(message);
    }
}

/** @brief Check literal PSKs and reject placeholders, invalid lengths and non-ASCII data. */
static void checkRPCPSKs()
{
    const std::string alertsPSK = "alerts-literal-PSK_with-base64url-characters-0123456789";
    const std::string converterPSK = "converter-literal-PSK_with-base64url-characters-0123456789";
    for (const auto &invalid : {std::string(), std::string("REPLACEME_RPC_ALERTS_PSK"),
                               std::string("REPLACEME_placeholder_that_is_long_enough"),
                               std::string(31, 'a'), std::string(129, 'a'),
                               std::string(64, ' '), std::string(64, '\0'), std::string(64, '\n'),
                               std::string(64, static_cast<char>(0x80))})
    {
        require(!RPCSecurity::isValidPSK(invalid), "Malformed RPC secret was accepted");
    }

    require(RPCSecurity::isValidPSK(alertsPSK) && RPCSecurity::isValidPSK(converterPSK),
            "Literal non-hexadecimal PSKs must be accepted, matching libMantids30");
    require(RPCSecurity::isValidPSK(std::string(32, 'g')) && RPCSecurity::isValidPSK(std::string(128, 'z')),
            "Valid key length boundaries must be accepted");
}

} // namespace UL3::Tests

/** @brief Run RPC secret validation checks without opening network listeners. */
int main()
{
    try
    {
        UL3::Tests::checkRPCPSKs();
        return 0;
    }
    catch (const std::exception &error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
