/** @file @brief Bounded, process-local OS resource sensing shared by the three services. */
#pragma once

#include <Mantids30/Runtime/Sensing/resource_sensing.h>
#include <Mantids30/Protocol/FastRPC1/fastrpc.h>
#include <boost/property_tree/ptree.hpp>
#include <string>

namespace UL3 {

/** @brief Adapt Runtime Sensing to application configuration and internal RPC. */
class ResourceSensing
{
public:
    /** @brief Construct an idle sensor; start() begins OS sampling. */
    ResourceSensing() = default;
    /** @brief Return the sensor belonging to the calling executable. */
    static ResourceSensing &instance();
    /**
     * @brief Start fresh in-memory histories at 3 s, 1 min and 60 min resolutions.
     * @param config Service configuration; ResourceMonitor.SamplesPerSeries defaults to 300.
     * @param component Stable process label (web, alerts or log2json).
     * @throws std::invalid_argument For a retention outside 1..3000 samples.
     * @note Lifecycle calls must be serialized by the application; reads are thread-safe.
     */
    void start(const boost::property_tree::ptree &config, const std::string &component);
    /** @brief Interrupt the next sampling deadline and join the worker; safe to repeat. */
    void stop();
    /**
     * @brief Read one bounded history in chronological order without sampling the OS.
     * @param resolution One of 3s, 1m or 60m.
     * @return Component, interval, capacity, latest sample and historical samples.
     * @throws std::invalid_argument For an unsupported resolution.
     */
    boost::json::object history(const std::string &resolution) const;
    /** @brief Validate the requested resolution and return this process's resource history. */
    static boost::json::value rpcHistory(const std::shared_ptr<void> &, const std::string &, const boost::json::value &request, const std::shared_ptr<void> &, const std::string &);

private:
    Mantids30::Runtime::Sensing::ResourceSensing m_sensor; ///< Own the reusable sampler.
};
} // namespace UL3
