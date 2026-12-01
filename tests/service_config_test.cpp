/** @file @brief Verify shared credentials, relative paths and deferred web variables. */
#include "service_config.h"
#include <Mantids30/Core/Helpers/propertytree.h>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <unistd.h>

namespace UL3::Tests {

/** @brief Fail verification in release builds as well as debug builds. */
static void require(bool condition, const char *message)
{
    if (!condition)
    {
        throw std::runtime_error(message);
    }
}

/** @brief Own a temporary configuration tree and restore the caller's working directory. */
struct ConfigurationFixture
{
    std::filesystem::path previous = std::filesystem::current_path();
    std::filesystem::path root = std::filesystem::temp_directory_path()
                                 / ("ul3-config-test-" + std::to_string(getpid()));

    /** @brief Copy the shipped configuration without modifying source file permissions. */
    ConfigurationFixture()
    {
        std::filesystem::copy(AUDIT_CONFIG_SOURCE, root, std::filesystem::copy_options::recursive);
    }

    /** @brief Restore the working directory before removing temporary configuration. */
    ~ConfigurationFixture()
    {
        std::filesystem::current_path(previous);
        std::filesystem::remove_all(root);
    }
};

/** @brief Check that all services observe one edited credential file and distinct collections. */
static void checkSharedConfiguration()
{
    ConfigurationFixture fixture;
    Mantids30::Runtime::Logs::AppLog log(Mantids30::Runtime::Logs::Mode::STANDARD);
    auto alerts = Configuration::loadServiceConfig(&log, fixture.root, "alerts.conf");
    auto converter = Configuration::loadServiceConfig(&log, fixture.root, "log2json.conf");
    require(alerts.has_value() && converter.has_value(), "Shipped backend configurations must load");
    require(std::filesystem::current_path() == fixture.root, "Paths must resolve from the common root");
    require(alerts->get<std::string>("Input.InputsPath") == "managed/alert-inputs.d", "Alert inputs must use their own collection");
    require(converter->get<std::string>("Inputs.File") == "managed/syslog-inputs.d", "Syslog inputs must use their own collection");

    // Startup must create missing parents, preserve existing collections and reject files as directories.
    const auto nested = fixture.root / "missing/managed/rules.d";
    require(Configuration::createConfigDirectories(&log, {nested}), "Missing directory parents must be created recursively");
    require(std::filesystem::is_directory(nested), "The collection directory must exist after startup preparation");
    std::ofstream(nested / "saved.json") << "{}";
    require(Configuration::createConfigDirectories(&log, {nested}), "Existing directories must be accepted");
    require(std::filesystem::is_regular_file(nested / "saved.json"), "Existing definitions must be preserved");
    require(!Configuration::createConfigDirectories(&log, {nested / "saved.json"}), "A regular file cannot be used as a directory");

    // Editing only the common source must update both RPC clients and the server.
    std::ofstream(fixture.root / "appvars.conf") << R"(AppVars
{
    AlertsPSK a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1
    Log2JSONPSK b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2
    RPCPort 43101
    RPCServerHost localhost
    ResourceSamplesPerSeries 17
    AuditURL https://audit.test
    AuthHost auth.test
    AppSyncPort 7081
    AuthHandlerPort 7080
    LoginPortalPort 8443
})";
    alerts = Configuration::loadServiceConfig(&log, fixture.root, "alerts.conf");
    converter = Configuration::loadServiceConfig(&log, fixture.root, "log2json.conf");
    auto web = Configuration::loadServiceConfig(&log, fixture.root, "webserver.conf", false);
    require(alerts && converter && web, "All services must load the shared deployment values");
    require(alerts->get<std::string>("RPCConnector.PSK") == "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1", "Alert key must come from the shared file");
    require(converter->get<std::string>("RPCConnector.PSK") == "b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2", "Converter key must come from the shared file");
    require(alerts->get<uint16_t>("RPCConnector.RemotePort") == 43101, "Numeric variables must resolve before parsing");
    require(converter->get<int>("ResourceMonitor.SamplesPerSeries") == 17, "Backend sensing must use shared retention");
    require(web->get<int>("ResourceMonitor.SamplesPerSeries") == 17, "Web sensing must use shared retention");
    require(web->get<std::string>("WebService.Login.RedirectURL") == "/login/?loggedIn=false",
            "Embedded login must stay on the application origin without redundant app parameters");
    require(!web->get_child_optional("AppVars.LoginPortalURL"), "Embedded login must not require a public portal URL");
    std::map<std::string, std::string> vars;
    for (const auto &variable : web->get_child("AppVars"))
    {
        vars.emplace(variable.first, variable.second.get_value<std::string>());
    }
    using Mantids30::Core::Helpers::PropertyTree;
    require(PropertyTree::get<std::string>(*web, "WebService.Login.Origins", vars) == "https://audit.test",
            "Embedded login callback checks must use the audit origin");
    require(PropertyTree::get<std::string>(*web, "WebService.API.Origins", vars) == "https://audit.test",
            "API and embedded login must share the same origin");
    require(PropertyTree::get<std::string>(*web, "WebService.APISync.APISyncHost", vars) == "auth.test",
            "APISync must use the shared authentication host");
    const auto &proxies = web->get_child("WebService.Proxies");
    for (const auto &proxy : proxies)
    {
        require(PropertyTree::get<std::string>(proxy.second, "RemoteHost", vars) == "auth.test",
                "Both proxies must use the shared authentication host");
        require(PropertyTree::get<bool>(proxy.second, "TLS.CheckTLSPeer", vars), "Proxy TLS peer verification must remain enabled");
        require(proxy.second.get<bool>("TransformCookiePath", false) == (proxy.first == "/login"),
                "Only login portal cookies must be scoped to the proxy prefix");
    }
    require(PropertyTree::get<std::string>(*web, "RPCServer.AlertsPSK", vars) == alerts->get<std::string>("RPCConnector.PSK"),
            "Web and alert client must resolve the same key");
    require(PropertyTree::get<std::string>(*web, "RPCServer.Log2JSONPSK", vars) == converter->get<std::string>("RPCConnector.PSK"),
            "Web and converter client must resolve the same key");

    require(!alerts->get_child_optional("RPCConnector.CAFile")
                && !converter->get_child_optional("RPCConnector.CAFile")
                && !web->get_child_optional("RPCServer.CertFile")
                && !web->get_child_optional("RPCServer.KeyFile"),
            "RPC must not depend on X.509 configuration");

    // Relative -c paths must work even though the loader establishes a new working directory.
    std::filesystem::current_path(fixture.root.parent_path());
    require(Configuration::loadServiceConfig(&log, fixture.root.filename(), "alerts.conf").has_value(),
            "Relative configuration roots must load");
    std::filesystem::remove(fixture.root / "appvars.conf");
    require(!Configuration::loadServiceConfig(&log, fixture.root, "alerts.conf"), "Missing shared configuration must fail");
    std::ofstream(fixture.root / "appvars.conf") << "AppVars {";
    require(!Configuration::loadServiceConfig(&log, fixture.root, "alerts.conf"), "Malformed shared configuration must fail");
}

} // namespace UL3::Tests

/** @brief Run shared deployment configuration regression checks. */
int main()
{
    try
    {
        UL3::Tests::checkSharedConfiguration();
        return 0;
    }
    catch (const std::exception &error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
