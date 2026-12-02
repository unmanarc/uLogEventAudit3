/**
 * @file
 * @brief Implementation for ul3_alert/src/input/inputs.
 */
#include "inputs.h"
#include <Mantids30/DataFormat/JSON/config_directory.h>
#include <Mantids30/Core/Helpers/random.h>
#include <cinttypes>
#include <fstream>

#include "../globals.h"

using namespace UL3::JSONALERT::Input;
using namespace Mantids30::Runtime;

std::list<std::unique_ptr<TcpServer>> Inputs::tcpServers;
std::mutex Inputs::registryMutex;
std::string Inputs::configFilePath;
bool Inputs::modified = false;

Inputs::Inputs() = default;

boost::json::array Inputs::getStats()
{
    boost::json::array inputStats;

    std::scoped_lock lock(registryMutex);
    for (const auto &inputServer : tcpServers)
    {
        inputStats.emplace_back(inputServer->getStats());
    }

    return inputStats;
}

boost::json::value Inputs::readInputs(bool *readOk)
{
    if (readOk)
    {
        *readOk = false;
    }
    try
    {
        auto definitions = Mantids30::DataFormat::JSON::readConfigDirectory(configFilePath);
        if (readOk)
        {
            *readOk = true;
        }
        return definitions;
    }
    catch (const std::exception &)
    {
        return {};
    }
}

bool Inputs::writeInputs(const boost::json::value &configValue)
{
    if (!configValue.is_array())
    {
        return false;
    }
    if (readInputs() == configValue)
    {
        return true;
    }
    try
    {
        Mantids30::DataFormat::JSON::writeConfigDirectory(configFilePath, configValue.as_array());
    }
    catch (const std::exception &)
    {
        return false;
    }
    modified = true;
    return true;
}

bool Inputs::addInput(boost::json::value configValue)
{
    bool readOk;
    boost::json::value configuredInputs = readInputs(&readOk);
    boost::json::array updatedInputs;
    if (!readOk)
    {
        return false;
    }

    if (!configValue.is_object())
    {
        return false;
    }
    const std::string inputId = *Mantids30::Core::Helpers::Random::createRandomString(8);
    boost::json::object inputConfig{{"id", inputId}};
    for (const auto &member : *configValue.if_object())
    {
        if (member.key() != "id")
        {
            inputConfig.emplace(member.key(), member.value());
        }
    }

    std::string listenAddress, description;
    uint16_t listenPort;

    listenAddress = std::string(Mantids30::DataFormat::JSON::ASSTRING(configValue, "ListenAddr", ""));
    listenPort = Mantids30::DataFormat::JSON::ASUINT(configValue, "ListenPort", 0);
    description = std::string(Mantids30::DataFormat::JSON::ASSTRING(configValue, "Description", ""));

    LOG_APP->log0(__func__, Logs::INFO, "Adding JSON input '%s' to config file: Description: '%s' / @%s:%" PRIu16, inputId.c_str(), description.c_str(), listenAddress.c_str(), listenPort);

    updatedInputs.emplace_back(std::move(inputConfig));
    // Read array:
    for (u_int32_t inputIndex = 0; inputIndex < configuredInputs.as_array().size(); inputIndex++)
    {
        updatedInputs.emplace_back(configuredInputs.as_array()[inputIndex]);
    }

    return writeInputs(updatedInputs);
}

bool Inputs::removeInput(const std::string &inputId)
{
    bool readOk;
    boost::json::value configuredInputs = readInputs(&readOk);
    boost::json::array updatedInputs;
    if (!readOk)
    {
        return false;
    }
    // Read array:
    for (u_int32_t inputIndex = 0; inputIndex < configuredInputs.as_array().size(); inputIndex++)
    {
        if (std::string(Mantids30::DataFormat::JSON::ASSTRING(configuredInputs.as_array()[inputIndex], "id", "")) != inputId)
        {
            updatedInputs.emplace_back(configuredInputs.as_array()[inputIndex]);
        }
        else
        {
            std::string listenAddress, description;
            uint16_t listenPort;

            listenAddress = std::string(Mantids30::DataFormat::JSON::ASSTRING(configuredInputs.as_array()[inputIndex], "ListenAddr", ""));
            listenPort = Mantids30::DataFormat::JSON::ASUINT(configuredInputs.as_array()[inputIndex], "ListenPort", 0);
            description = std::string(Mantids30::DataFormat::JSON::ASSTRING(configuredInputs.as_array()[inputIndex], "Description", ""));

            LOG_APP->log0(__func__,
                          Logs::INFO,
                          "Removing JSON input '%s' from config file: Description: '%s' / @%s:%" PRIu16,
                          Mantids30::DataFormat::JSON::ASCSTRING(configuredInputs.as_array()[inputIndex], "id", ""),
                          description.c_str(),
                          listenAddress.c_str(),
                          listenPort);
        }
    }

    return writeInputs(updatedInputs);
}

bool Inputs::loadConfig()
{
    LOG_APP->log0(__func__, Logs::INFO, "Loading inputs from file: %s", configFilePath.c_str());

    bool readOk;
    boost::json::value configuredInputs = readInputs(&readOk);

    if (!readOk)
    {
        return false;
    }

    // Read array:
    for (u_int32_t inputIndex = 0; inputIndex < configuredInputs.as_array().size(); inputIndex++)
    {
        auto inputServer = std::make_unique<TcpServer>();
        if (!inputServer->loadConfig(configuredInputs.as_array()[inputIndex]))
        {
            continue;
        }
        std::scoped_lock lock(registryMutex);
        tcpServers.push_back(std::move(inputServer));
    }
    return true;
}

void Inputs::startThreads()
{
    std::scoped_lock lock(registryMutex);
    for (const auto &inputServer : tcpServers)
    {
        inputServer->startListener();
    }
}

void Inputs::setConfigFilePath(const std::string &value)
{
    configFilePath = value;
}

bool Inputs::getModified()
{
    return modified;
}
