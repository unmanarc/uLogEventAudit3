/** @file @brief Load one shared deployment file and service-specific defaults. */
#include "service_config.h"
#include <Mantids30/Core/Helpers/propertytree.h>
#include <Mantids30/Runtime/Service/program_config.h>
#include <map>
#include <stdexcept>

namespace UL3::Configuration {

bool createConfigDirectories(Mantids30::Runtime::Logs::AppLog *log,
                             std::initializer_list<std::filesystem::path> directories)
{
    try
    {
        for (const auto &directory : directories)
        {
            // Existing directories are preserved, including their saved JSON definitions.
            std::filesystem::create_directories(directory);
        }
        return true;
    }
    catch (const std::exception &error)
    {
        log->log0(__func__, Mantids30::Runtime::Logs::CRITICAL, "Cannot create configuration directory: %s", error.what());
        return false;
    }
}

/** @brief Expand leaf values once while preserving property names and tree structure. */
static void expandTree(boost::property_tree::ptree &tree, const std::map<std::string, std::string> &vars)
{
    tree.data() = Mantids30::Core::Helpers::PropertyTree::get<std::string>(tree, "", vars);
    for (auto &child : tree)
    {
        expandTree(child.second, vars);
    }
}

std::optional<boost::property_tree::ptree> loadServiceConfig(
    Mantids30::Runtime::Logs::AppLog *log, const std::filesystem::path &directory,
    const std::string &serviceFile, bool expandVariables)
{
    using Mantids30::Runtime::Service::Config::Loader;
    try
    {
        const auto root = std::filesystem::absolute(directory);
        const auto serviceConfigFile = "services/" + serviceFile;
        // The runtime loader supplies defaults for absent files; deployment files are required here.
        for (const auto &file : {std::string("appvars.conf"), serviceConfigFile})
        {
            if (!std::filesystem::is_regular_file(root / file))
            {
                throw std::runtime_error("Missing configuration file: " + (root / file).string());
            }
        }
        auto shared = Loader::loadSecureApplicationConfig(log, root.string(), "appvars.conf");
        auto config = Loader::loadSecureApplicationConfig(log, root.string(), serviceConfigFile);
        if (!shared || !config)
        {
            return std::nullopt;
        }
        const auto &appVars = shared->get_child("AppVars");
        std::map<std::string, std::string> vars;
        for (const auto &variable : appVars)
        {
            vars.emplace(variable.first, variable.second.get_value<std::string>());
        }
        for (auto &section : *config)
        {
            // Web builders own runtime credentials; logs and sensing have no template-aware loader.
            if (expandVariables || section.first == "Logs" || section.first == "ResourceMonitor")
            {
                expandTree(section.second, vars);
            }
        }
        // Keep the common source authoritative; service settings cannot redefine deployment values.
        config->put_child("AppVars", appVars);
        std::filesystem::current_path(root);
        return config;
    }
    catch (const std::exception &error)
    {
        log->log0(__func__, Mantids30::Runtime::Logs::CRITICAL, "Cannot load service configuration: %s", error.what());
        return std::nullopt;
    }
}

} // namespace UL3::Configuration
