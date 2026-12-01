/**
 * @file
 * @brief Implementation for ul3_web/src/rpcserverimpl.
 */
#include "rpcserverimpl.h"
#include "globals.h"
#include <Mantids30/Core/Helpers/propertytree.h>
#include "resource_sensing.h"
#include "rpc_psk.h"
#include <Mantids30/Network/Sockets/socket_tls.h>
using namespace Mantids30;
using namespace UL3::WEB;
using Mantids30::Core::Helpers::PropertyTree;
void RpcServerImpl::onRpcConnected(void *, const std::shared_ptr<Network::Sockets::Socket_Stream> &socket)
{
    // MultiThreaded invokes this only after TLS authenticates an identity from the PSK wallet.
    const auto identity = socket->getPeerName();
    const auto tlsSocket = std::static_pointer_cast<Network::Sockets::Socket_TLS>(socket);
    LOG_APP->log1(__func__, socket->getRemotePairStr(), Runtime::Logs::INFO,
                  "RPC TLS-PSK client connected (identity=%s, cipher=%s)",
                  identity.c_str(), tlsSocket->getTLSConnectionCipherName().c_str());
    Globals::fastRpc->processConnection(socket, identity);
}

bool RpcServerImpl::createRpcListener()
{
    const auto &config = Globals::config;
    const auto vars = Globals::getAppVars();
    const auto alertsPSK = PropertyTree::get<std::string>(config, "RPCServer.AlertsPSK", "", vars);
    const auto log2jsonPSK = PropertyTree::get<std::string>(config, "RPCServer.Log2JSONPSK", "", vars);
    if (!UL3::RPCSecurity::isValidPSK(alertsPSK) || !UL3::RPCSecurity::isValidPSK(log2jsonPSK) || alertsPSK == log2jsonPSK)
    {
        LOG_APP->log0(__func__, Runtime::Logs::CRITICAL, "Configure distinct RPC PSKs with 32..128 non-whitespace ASCII characters and no placeholders");
        return false;
    }
    auto socket = std::make_shared<Network::Sockets::Socket_TLS>();
    socket->tlsKeys.addPSKToServer(UL3::RPCSecurity::AlertsIdentity, alertsPSK);
    socket->tlsKeys.addPSKToServer(UL3::RPCSecurity::Log2JSONIdentity, log2jsonPSK);
    // Select the address family separately; listenOn's third argument is a receive-buffer byte count.
    socket->setUseIPv6(PropertyTree::get<bool>(config, "RPCServer.UseIPv6", false, vars));
    if (!socket->listenOn(PropertyTree::get<uint16_t>(config, "RPCServer.ListenPort", 33001, vars),
                          PropertyTree::get<std::string>(config, "RPCServer.ListenAddr", "127.0.0.1", vars).c_str()))
    {
        LOG_APP->log0(__func__, Runtime::Logs::CRITICAL, "Cannot start internal TLS-PSK listener: %s", socket->getLastError().c_str());
        return false;
    }
    Globals::fastRpc = std::make_shared<Protocol::FastRPC1>();
    Globals::fastRpc->setRemoteExecutionDisconnectedTries(0);
    Globals::fastRpc->addMethod("stats.ResourceMonitor", {&UL3::ResourceSensing::rpcHistory, nullptr});
    Globals::rpcListener = std::make_shared<Network::Sockets::Acceptors::MultiThreaded>();
    Globals::rpcListener->parameters.setMaxConcurrentClients(PropertyTree::get<uint32_t>(config, "RPCServer.MaxClients", 16, vars));
    Globals::rpcListener->callbacks.onClientConnected = onRpcConnected;
    Globals::rpcListener->addAcceptorSocket(socket);
    Globals::rpcListener->startInBackground();
    return true;
}
