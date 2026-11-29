/** @file @brief Application resource sensing configuration and RPC adapter. */
#include "resource_sensing.h"
#include <stdexcept>

UL3::ResourceSensing &UL3::ResourceSensing::instance()
{
    static ResourceSensing sensor;
    return sensor;
}

void UL3::ResourceSensing::start(const boost::property_tree::ptree &config, const std::string &component)
{
    // Bound both memory usage and the size of an individual FastRPC response.
    const auto capacity = config.get<int64_t>("ResourceMonitor.SamplesPerSeries", 300);
    if (capacity < 1 || capacity > 3000)
    {
        throw std::invalid_argument("ResourceMonitor.SamplesPerSeries must be between 1 and 3000");
    }
    m_sensor.start(static_cast<size_t>(capacity),
                   {{"3s", std::chrono::seconds(3)}, {"1m", std::chrono::seconds(60)},
                    {"60m", std::chrono::seconds(3600)}}, component);
}

void UL3::ResourceSensing::stop()
{
    m_sensor.stop();
}

boost::json::object UL3::ResourceSensing::history(const std::string &resolution) const
{
    return m_sensor.history(resolution);
}

boost::json::value UL3::ResourceSensing::rpcHistory(const std::shared_ptr<void> &, const std::string &, const boost::json::value &request, const std::shared_ptr<void> &, const std::string &)
{
    const auto *resolution = request.is_object() ? request.as_object().if_contains("resolution") : nullptr;
    if (!resolution || !resolution->is_string())
    {
        return boost::json::object{{"error", "invalid_resolution"}};
    }
    try
    {
        return instance().history(std::string(resolution->as_string()));
    }
    catch (const std::invalid_argument &)
    {
        return boost::json::object{{"error", "invalid_resolution"}};
    }
}
