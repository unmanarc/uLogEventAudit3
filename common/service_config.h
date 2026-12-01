/** @file @brief Shared deployment configuration for all audit services. */
#pragma once

#include <Mantids30/Runtime/Logs/applog.h>
#include <boost/property_tree/ptree.hpp>
#include <filesystem>
#include <initializer_list>
#include <optional>
#include <string>

namespace UL3::Configuration {

/**
 * @brief Recursively create runtime configuration directories before loading collections.
 * @param log Logger receiving filesystem failure diagnostics.
 * @param directories Configured paths, relative to the common configuration root or absolute.
 * @return True when every directory exists; false for permission errors or non-directory paths.
 */
bool createConfigDirectories(Mantids30::Runtime::Logs::AppLog *log,
                             std::initializer_list<std::filesystem::path> directories);

/**
 * @brief Load shared AppVars and a service's Boost INFO configuration.
 * @param log Logger used for loading and failure diagnostics.
 * @param directory Common configuration root; all relative runtime paths use it.
 * @param serviceFile Filename beneath services/, without directory components.
 * @param expandVariables Resolve all values now; defer for web runtime credentials.
 * @return Configuration with literal AppVars, or no value on any loading failure.
 * @note Successful loading changes the working directory to the configuration root.
 */
std::optional<boost::property_tree::ptree> loadServiceConfig(
    Mantids30::Runtime::Logs::AppLog *log, const std::filesystem::path &directory,
    const std::string &serviceFile, bool expandVariables = true);

} // namespace UL3::Configuration
