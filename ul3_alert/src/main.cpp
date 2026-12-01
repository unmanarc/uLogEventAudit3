/**
 * @file
 * @brief Implementation for ul3_alert/src/main.
 */
#include <Mantids30/Runtime/Service/application.h>

#include <Mantids30/Network/Sockets/socket_tcp.h>
#include <Mantids30/Network/Sockets/socket_tls.h>

#include "globals.h"
#include "service_config.h"
#include "rpc_psk.h"
#include "resource_sensing.h"
#include "rpcimpl.h"
#include <config.h>

#include "rules/rules.h"

#include "input/inputs.h"

#include <sys/types.h>

#include <csignal>
#include <dirent.h>
#include <pwd.h>
#include <unistd.h>

#include <cinttypes>
#include <sys/stat.h>

using namespace UL3::JSONALERT;

using namespace Mantids30::Runtime;
using namespace Mantids30::Runtime::Service;

/** @brief Connect the Mantids30 application lifecycle to this executable. */
class Main : public Application
{
public:
    /**
     * @brief Handle the Mantids30 shutdown hook for this executable.
     */
    void _shutdown() override
    {
        UL3::ResourceSensing::instance().stop();
    }

    /**
     * @brief Start this executable's listeners and service-lifetime workers.
     * @param globalArguments Mantids30 service settings and startup arguments.
     * @return Service startup exit status.
     */
    int _start(int, char *[], Arguments::GlobalArguments *globalArguments) override
    {
        // Start input threads...
        Input::Inputs::startThreads();

        std::thread(RpcImpl::runRpcClient).detach();

        LOG_APP->log0(__func__, Logs::INFO, (globalArguments->getDaemonName() + " initialized with PID: %d").c_str(), getpid());
        return 0;
    }

    /**
     * @brief Configure service identity, lifecycle options and command-line arguments.
     * @param globalArguments Mantids30 service argument registry being initialized.
     */
    void _initvars(int, char *[], Arguments::GlobalArguments *globalArguments) override
    {
        // init variables (pre-config):
        globalArguments->setInifiniteWaitAtEnd(true);

        globalArguments->softwareLicense = "SSPL-1.0 OR LicenseRef-Commercial (https://spdx.org/licenses/SSPL-1.0.html)";
        globalArguments->addAuthor({"Aarón Mizrachi", "aaron@unmanarc.com"});
        globalArguments->setVersion(atoi(PROJECT_VER_MAJOR), atoi(PROJECT_VER_MINOR), atoi(PROJECT_VER_PATCH), "a");
        globalArguments->softwareDescription = PROJECT_DESCRIPTION;

        globalArguments->addCommandLineOption("Service Options",
                                              'c',
                                              "config-dir",
                                              "Configuration directory",
                                              "/etc/ulogeventaudit3",
                                              Mantids30::Core::Memory::Abstract::Var::Type::STRING);
    }

    /**
     * @brief Load service configuration and initialize resources before worker startup.
     * @param globalArguments Parsed Mantids30 arguments selecting the configuration directory.
     * @return True when configuration and resource initialization succeed.
     */
    bool _config(int, char *[], Arguments::GlobalArguments *globalArguments) override
    {
        Mantids30::Network::Sockets::Socket_TLS::prepareTLS();

        std::string configDirectory = globalArguments->getCommandLineOptionValue("config-dir")->toString();

        // process config:
        unsigned int logMode = Logs::Mode::STANDARD;

        Logs::AppLog initLog(Logs::Mode::STANDARD);
        initLog.enableEmptyFieldLogging = true;
        initLog.enableAttributeNameLogging = false;
        initLog.userFieldMinWidth = 1;

        // start program.
        initLog.log(__func__, "", "", Logs::INFO, 2048, "Starting... (Build date %s %s), PID: %" PRIi32, __DATE__, __TIME__, getpid());
        initLog.log0(__func__, Logs::INFO, "Using config dir: %s", configDirectory.c_str());
        const auto config = UL3::Configuration::loadServiceConfig(&initLog, configDirectory, "alerts.conf");
        if (!config)
        {
            return false;
        }
        const auto &mainConfig = *config;

        *(Globals::getMainConfig()) = mainConfig;

        if (mainConfig.get<bool>("Logs.ToSyslog", true))
        {
            logMode |= Logs::Mode::SYSLOG;
        }
        Globals::setAppLog(std::make_unique<Logs::AppLog>(logMode));
        LOG_APP->enableEmptyFieldLogging = true;
        LOG_APP->enableColorLogging = mainConfig.get<bool>("Logs.ShowColors", true);
        LOG_APP->enableDateLogging = mainConfig.get<bool>("Logs.ShowDate", true);
        LOG_APP->userFieldMinWidth = 1;
        LOG_APP->enableAttributeNameLogging = false;
        LOG_APP->setDebug(Globals::getMainConfig()->get<bool>("Logs.Debug", false));

        if (!UL3::RPCSecurity::isValidPSK(mainConfig.get<std::string>("RPCConnector.PSK", "")))
        {
            LOG_APP->log0(__func__, Logs::CRITICAL, "Configure a non-placeholder RPC PSK with 32..128 non-whitespace ASCII characters");
            return false;
        }

        if (!UL3::Configuration::createConfigDirectories(LOG_APP,
                {"managed",
                 mainConfig.get<std::string>("Input.InputsPath", "managed/alert-inputs.d"),
                 mainConfig.get<std::string>("Filters.RulesPath", "managed/rules.d"),
                 mainConfig.get<std::string>("Filters.ActionsPath", "managed/actions.d")}))
        {
            return false;
        }

        Input::Inputs::setConfigFilePath(Globals::getMainConfig()->get<std::string>("Input.InputsPath", "managed/alert-inputs.d"));
        Filters::Rules::setRulesFilePath(Globals::getMainConfig()->get<std::string>("Filters.RulesPath", "managed/rules.d"));
        Filters::Rules::setActionsFilePath(Globals::getMainConfig()->get<std::string>("Filters.ActionsPath", "managed/actions.d"));

        Filters::Rules::setEvaluationQueueMaxSize(Globals::getMainConfig()->get<size_t>("Filters.QueueSize", 100000));
        Filters::Rules::setQueuePushTimeoutMs(Globals::getMainConfig()->get<uint64_t>("Filters.QueueMaxPushWaitTimeInMS", 0));
        Filters::Rules::setQueuePopTimeoutMs(Globals::getMainConfig()->get<uint64_t>("Filters.ThreadMaxPopTimeInMS", 10000));
        Filters::Rules::reloadActions();
        Filters::Rules::reloadRules();
        Filters::Rules::startEvaluationThreads(Globals::getMainConfig()->get<uint32_t>("Filters.Threads", 16));

        if (!Input::Inputs::loadConfig())
        {
            initLog.log0(__func__, Logs::CRITICAL, "Error loading inputs configuration.");
            return false;
        }

        try
        {
            UL3::ResourceSensing::instance().start(mainConfig, "alerts");
        }
        catch (const std::exception &error)
        {
            LOG_APP->log0(__func__, Logs::CRITICAL, "Cannot start resource sensing: %s", error.what());
            return false;
        }
        return true;
    }
};

/**
 * @brief Run this executable through the Mantids30 application lifecycle.
 * @param argc Number of command-line arguments.
 * @param argv Command-line argument vector owned by the runtime.
 * @return Exit status returned by Mantids30.
 */
int main(int argc, char *argv[])
{
    Main application;
    return StartApplication(argc, argv, &application);
}
