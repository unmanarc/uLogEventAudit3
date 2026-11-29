/** @file @brief Verify application sensing configuration and RPC compatibility. */
#include "resource_sensing.h"
#include <iostream>
#include <thread>
#include <stdexcept>

using UL3::ResourceSensing;

/** @brief Fail checks in release builds as well as debug builds. */
static void require(bool condition, const char *message)
{
    if (!condition)
    {
        throw std::runtime_error(message);
    }
}

/** @brief Wait for the real worker without assuming a particular scheduling delay. */
static boost::json::object waitForSample(ResourceSensing &sensor, int64_t after)
{
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(6);
    do
    {
        auto history = sensor.history("3s");
        if (history.at("latest").is_object() && history.at("latest").as_object().at("timestamp").as_int64() > after)
        {
            return history;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    while (std::chrono::steady_clock::now() < deadline);
    throw std::runtime_error("Sensor failed to publish a sample");
}

/** @brief Check independent baselines, history eviction, validation and prompt joined shutdown. */
static void checkLifecycle()
{
    ResourceSensing sensor;
    boost::property_tree::ptree config;
    for (const auto capacity : {-1, 0, 3001})
    {
        config.put("ResourceMonitor.SamplesPerSeries", capacity);
        bool rejected = false;
        try
        {
            sensor.start(config, "test");
        }
        catch (const std::invalid_argument &)
        {
            rejected = true;
        }
        require(rejected, "Invalid retention accepted");
    }
    config.put("ResourceMonitor.SamplesPerSeries", 1);
    sensor.start(config, "test");
    const auto first = waitForSample(sensor, 0);
    const auto firstTimestamp = first.at("latest").as_object().at("timestamp").as_int64();
    const auto second = waitForSample(sensor, firstTimestamp);
    require(second.at("samples").as_array().size() == 1, "History exceeded retention");
    require(second.at("capacity").as_uint64() == 1 && second.at("component").as_string() == "test", "Metadata lost");
    require(second.at("latest") == second.at("samples").as_array().back(), "Latest sample does not match history");
    require(second.at("latest").as_object().at("processCpuPercent").is_double(), "CPU baseline never advanced");
    for (const auto *resolution : {"1m", "60m"})
    {
        const auto history = sensor.history(resolution);
        require(history.at("samples").as_array().size() == 1, "Coarse series sampled at the fast interval");
        require(history.at("latest").as_object().at("processCpuPercent").is_null(), "Coarse CPU reused fast baseline");
    }
    bool rejected = false;
    try
    {
        sensor.history("invalid");
    }
    catch (const std::invalid_argument &)
    {
        rejected = true;
    }
    require(rejected, "Unknown resolution accepted");
    const auto before = std::chrono::steady_clock::now();
    sensor.stop();
    sensor.stop();
    require(std::chrono::steady_clock::now() - before < std::chrono::seconds(1), "Shutdown waited for a sample deadline");
    require(!sensor.history("3s").at("running").as_bool(), "Stopped sensor still running");
    sensor.start({}, "restarted");
    const auto restarted = waitForSample(sensor, 0);
    require(restarted.at("capacity").as_uint64() == 300, "Default retention changed");
    require(restarted.at("samples").as_array().size() == 1, "Restart retained old history");
    require(restarted.at("latest").as_object().at("processCpuPercent").is_null(), "Restart retained CPU baseline");
    const Mantids30::Protocol::FastRPC1::Method method{&ResourceSensing::rpcHistory, nullptr};
    for (const auto &request : {boost::json::value(nullptr), boost::json::value(boost::json::object{}), boost::json::value(boost::json::object{{"resolution", "wrong"}})})
    {
        const auto result = method.method(nullptr, "SERVER", request, nullptr, "");
        require(result.as_object().at("error").as_string() == "invalid_resolution", "RPC accepted malformed resolution");
    }
}

/** @brief Exercise the application adapter and its existing RPC contract. */
int main()
{
    try
    {
        checkLifecycle();
        std::cout << "PASS: resource deltas, independent resolutions, bounded histories and shutdown\n";
        return 0;
    }
    catch (const std::exception &error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
