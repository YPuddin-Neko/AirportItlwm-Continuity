# SPDX-License-Identifier: GPL-2.0-or-later
import unittest

import test_awdl_preview112 as p112
import test_regressions as support
from test_offline import definition


class V2511AWDLInterfaceTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v2511_1_awdl_ifnet_mtu_1500_baudrate_866_7_mbps_and_ipv6_1500b_roundtrip(self):
        eth_attach = definition(
            "AirportItlwm/AirportItlwmEthernetInterface.cpp",
            "AirportItlwmEthernetInterface::attachToDataLinkLayer",
        )
        src = f"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <vector>
#include "AirportItlwm/AWDL/DataFrame.hpp"

#define KERNEL 1
#define AIRPORT_WCL 1
#define __IO80211_TARGET 150200
#define __MAC_15_2 150200
#define IFNAMSIZ 16
#define XYLog(...) ((void)0)
#define kIOEthernetAddressSize 6
#define kIOInterfaceUnit "IOInterfaceUnit"
#define kIOInterfaceNamePrefix "IOInterfaceNamePrefix"
#define kIOMACAddress "IOMACAddress"
#define OSDynamicCast(cls, ptr) dynamic_cast<cls *>(ptr)

using IOReturn = int;
using IOOptionBits = unsigned int;
using UInt8 = uint8_t;
enum {{
    kIOReturnSuccess = 0,
    kIOReturnError = -1,
    kIOReturnNotReady = -2,
    APPLE80211_VIF_INFRA = 0,
    APPLE80211_VIF_AWDL = 6,
    APPLE80211_VIF_LOW_LATENCY = 7
}};
struct ether_addr {{ uint8_t octet[6]; }};
using IOEthernetAddress = ether_addr;

struct Ifnet {{
    const char *name = "awdl";
    unsigned unit = 0;
    uint32_t mtu = 1500;
    uint64_t baudrate = 0;
    uint32_t sndqMaxlen = 128;
    bool lladdrSet = false;
}};
using ifnet_t = Ifnet *;
static const char *ifnet_name(ifnet_t i) {{ return i->name; }}
static unsigned ifnet_unit(ifnet_t i) {{ return i->unit; }}
static int ifnet_set_lladdr(ifnet_t i, const void *, size_t) {{ i->lladdrSet = true; return 0; }}
static int ifnet_set_mtu(ifnet_t i, uint32_t m) {{ i->mtu = m; return 0; }}
static int ifnet_set_baudrate(ifnet_t i, uint64_t b) {{ i->baudrate = b; return 0; }}
static int ifnet_set_sndq_maxlen(ifnet_t i, uint32_t m) {{ i->sndqMaxlen = m; return 0; }}

struct OSObject {{ virtual ~OSObject() = default; }};
struct OSData : OSObject {{ static OSData *withBytes(const void *, size_t) {{ return nullptr; }} }};
struct OSString : OSObject {{ static OSString *withCString(const char *) {{ return nullptr; }} }};
struct OSNumber : OSObject {{ static OSNumber *withNumber(unsigned long long, unsigned) {{ return nullptr; }} }};
struct IOService : OSObject {{
    bool published = false;
    virtual void registerService() {{ published = true; }}
    void setProperty(const char *, const void *) {{}}
    void setProperty(const char *, void *, unsigned) {{}}
}};
struct IOCommandGate : OSObject {{
    using Action = IOReturn (*)(OSObject *, void *, void *, void *, void *);
    IOReturn runAction(Action act, void *a0 = nullptr, void *a1 = nullptr,
                       void *a2 = nullptr, void *a3 = nullptr) {{
        return act(nullptr, a0, a1, a2, a3);
    }}
}};
struct IO80211SkywalkInterface : IOService {{
    int role = APPLE80211_VIF_AWDL;
    ether_addr mac = {{{{0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee}}}};
    int getInterfaceRole() const {{ return role; }}
    IOReturn getHardwareAddress(ether_addr *out) {{ *out = mac; return kIOReturnSuccess; }}
    IOReturn prepareBSDInterface(ifnet_t ifp, int) {{
        if (role == APPLE80211_VIF_AWDL) {{
            ifp->mtu = 1484;
            ifp->baudrate = 0;
        }}
        return kIOReturnSuccess;
    }}
}};
struct AirportItlwm : IOService {{
    bool scheduleCalled = false;
    bool scheduleLLWRegistration() {{ scheduleCalled = true; return true; }}
}};
struct IONetworkInterface : IOService {{
    IOService *ctrl = nullptr;
    Ifnet ifnet;
    bool attached = false;
    IOService *getController() const {{ return ctrl; }}
    ifnet_t getIfnet() {{ return attached ? &ifnet : nullptr; }}
    bool setInterfaceSubType(uint32_t) {{ return true; }}
    virtual IOReturn attachToDataLinkLayer(IOOptionBits, void *) {{ attached = true; return kIOReturnSuccess; }}
    virtual void detachFromDataLinkLayer(IOOptionBits, void *) {{ attached = false; }}
}};
struct AirportItlwmEthernetInterface : IONetworkInterface {{
    using super = IONetworkInterface;
    IO80211SkywalkInterface *interface = nullptr;
    IOCommandGate *_fCommandGate = nullptr;
    bool isAttach = false;
    static IOReturn prepareBSDGated(OSObject *, void *arg0, void *, void *, void *) {{
        auto *self = static_cast<AirportItlwmEthernetInterface *>(arg0);
        return self->interface->prepareBSDInterface(self->getIfnet(), 0);
    }}
    IOReturn attachToDataLinkLayer(IOOptionBits options, void *parameter) override;
}};

{eth_attach}

int main() {{
    IOCommandGate gate;
    AirportItlwm owner;

    // 1. AWDL ifnet: peerToPeerConfigureIfnet downgrades MTU to 1484; attach overrides
    //    to MTU 1500, baudrate 866.7 Mbps, and sndq_maxlen 512.
    IO80211SkywalkInterface awdlVif;
    awdlVif.role = APPLE80211_VIF_AWDL;
    AirportItlwmEthernetInterface awdlEth;
    awdlEth.ctrl = &owner;
    awdlEth.interface = &awdlVif;
    awdlEth._fCommandGate = &gate;
    awdlEth.ifnet.name = "awdl";
    awdlEth.ifnet.unit = 0;
    assert(awdlEth.attachToDataLinkLayer(0, nullptr) == kIOReturnSuccess);
    assert(awdlEth.isAttach);
    assert(awdlEth.ifnet.lladdrSet);
    assert(awdlEth.ifnet.mtu == 1500);
    assert(awdlEth.ifnet.baudrate == 866700000ULL);
    assert(awdlEth.ifnet.sndqMaxlen == 512);
    assert(owner.scheduleCalled);

    // 2. Infra ifnet keeps 2048 sndq_maxlen and untouched MTU/baudrate.
    IO80211SkywalkInterface infraVif;
    infraVif.role = APPLE80211_VIF_INFRA;
    AirportItlwmEthernetInterface infraEth;
    infraEth.ctrl = &owner;
    infraEth.interface = &infraVif;
    infraEth._fCommandGate = &gate;
    infraEth.ifnet.name = "en";
    infraEth.ifnet.unit = 1;
    infraEth.ifnet.mtu = 1500;
    infraEth.ifnet.baudrate = 0;
    assert(infraEth.attachToDataLinkLayer(0, nullptr) == kIOReturnSuccess);
    assert(infraEth.ifnet.sndqMaxlen == 2048);
    assert(infraEth.ifnet.mtu == 1500);
    assert(infraEth.ifnet.baudrate == 0);

    // 3. Full 1500-byte IPv6 payload (1514-byte Ethernet) round-trips cleanly through DataFrame.
    std::vector<uint8_t> eth(1514, 0);
    const uint8_t dst[6] = {{0x02, 0x10, 0x20, 0x30, 0x40, 0x50}};
    const uint8_t src[6] = {{0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee}};
    std::memcpy(eth.data(), dst, 6);
    std::memcpy(eth.data() + 6, src, 6);
    eth[12] = 0x86; eth[13] = 0xdd;
    eth[14] = 0x60;
    const uint16_t ipPayload = 1460;
    eth[18] = uint8_t(ipPayload >> 8); eth[19] = uint8_t(ipPayload);
    eth[20] = 17; eth[21] = 64;
    for (size_t k = 54; k < eth.size(); ++k) eth[k] = uint8_t(k & 0xff);

    std::vector<uint8_t> mpdu(1514 + 32, 0);
    const size_t mpduLen = AirportAWDL::dataFromEthernet(
        eth.data(), eth.size(), mpdu.data(), mpdu.size(), 42, 7);
    assert(mpduLen > eth.size());
    std::vector<uint8_t> decoded(1514, 0);
    AirportAWDL::DataBatch parsed = {{}};
    assert(AirportAWDL::parseDataMPDU(mpdu.data(), mpduLen, parsed) == AirportAWDL::ParseResult::Valid);
    assert(parsed.count == 1);
    assert(AirportAWDL::ethernetFromData(parsed.frames[0], decoded.data(), decoded.size()) == eth.size());
    assert(decoded == eth);
    return 0;
}}
"""
        self.compile_run(src)

    def test_v2511_2_can_aggregate_suppressed_under_pure_rx_small_ack_bypass(self):
        main_body = r"""
int main() {
    const uint8_t peerAddr[] = {2, 0, 0, 0, 0, 9};

    auto configurePeerAndSchedule = [&](AirportItlwmAWDLInterface &i) {
        dataPeer(i, peerAddr);
        i.device.awdlRadio.listener = true;
        i.device.loop.gated = true;
        i.device.awdlRadio.infraChannel = 48;
        i.nextActionUS = i.nextMIFUS = clockUS + 10000000ULL;

        auto *peer = i.device.awdlPeers.find(peerAddr, clockUS);
        assert(peer);
        for (unsigned s = 0; s < 16; ++s) {
            i.sync.channels[s] = 149;
            i.sync.channelClasses[s] = 128;
            peer->sequence.channel[s] = 149;
            peer->sequence.flags[s] = 128;
        }
        peer->sequence.count = 16;
        peer->haveSequence = true;
        peer->metadata.fields |= AirportAWDL::HTCapabilities;
        peer->metadata.htCapabilities = AirportAWDL::HTCapSGI20 | AirportAWDL::HTCapLDPC;
        peer->metadata.rxHTMcs = 0xff;
        peer->htCapabilitiesReceivedUS = clockUS;
        peer->lastSeenUS = peer->syncReceivedUS = peer->sequenceReceivedUS =
            peer->electionV2ReceivedUS = clockUS;
        i.sync.epochCounter = 0;
        i.sync.epochUS = clockUS;
        peer->sync.windowCounter = 0;
        peer->sync.nextWindowTU = 64;
        peer->sync.phyTxTime = peer->sync.targetTxTime = uint32_t(clockUS);
        clockUS += 5000ULL;

        i.tick();
        assert(i.device.awdlTxWindowOpen());
        assert(i.device.awdlRadio.channel == 149);
    };

    // 1. Pure-RX small ACKs must NOT pair via canAggregate() in either drainPendingData()
    //    or tick(), keeping Station 4 paused and submitting each ACK as a single MPDU.
    for (int useTick : {0, 1}) {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        configurePeerAndSchedule(i);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.amsdu = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 71;
        tx.epoch = i.device.dmaEpoch;
        tx.lastDataUS = clockUS - 3000000ULL;
        tx.lastHeavyDataUS = 0;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        i.device.com.txq[3].queued = 0;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 99, 0x11));
        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 99, 0x12));
        if (useTick) i.tick();
        else i.drainPendingData();

        assert(i.device.data == 2);
        assert(i.pendingCount == 0);
        assert(i.dataAggregatesSubmitted == 0);
        assert(tx.paused);
        i.drain();
    }

    // 2. When heavy TX is active and Station 4 is open with A-MSDU agreed, two heavy
    //    frames still aggregate normally.
    {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        configurePeerAndSchedule(i);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = false;
        tx.amsdu = true;
        tx.queue = 3;
        tx.window = 64;
        tx.windowEndUS = clockUS + 50000ULL;
        tx.cookie = 72;
        tx.epoch = i.device.dmaEpoch;
        tx.lastDataUS = clockUS;
        tx.lastHeavyDataUS = clockUS;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        i.device.com.txq[3].queued = 0;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 600, 0x21));
        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 600, 0x22));
        i.drainPendingData();

        assert(i.device.data == 1);
        assert(i.pendingCount == 0);
        assert(i.dataAggregatesSubmitted == 1);
        i.drain();
    }

    assert(!allocations);
    return 0;
}
"""
        src = p112._tick_harness(main_body)
        self.compile_run(src)

    def test_v2511_3_heavy_tx_burst_guard_during_rx_prevents_single_frame_latch_and_allows_burst(self):
        main_body = r"""
int main() {
    const uint8_t peerAddr[] = {2, 0, 0, 0, 0, 9};

    // 1. During active heavy RX with !heavyTransmitActive, frames #1..#3 (>= 512 B)
    //    do NOT latch lastHeavyDataUS, lastDataUS, or call noteAWDLTXBlockAck.
    //    An expired (> 250 ms) window resets the burst count; frame #4 within 250 ms latches.
    {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        dataPeer(i, peerAddr);
        i.device.awdlRadio.listener = true;
        i.device.loop.gated = true;

        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 81;
        tx.epoch = i.device.dmaEpoch;
        tx.lastDataUS = clockUS - 3000000ULL;
        tx.lastHeavyDataUS = 0;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        const uint64_t savedLastDataUS = tx.lastDataUS;

        for (unsigned k = 0; k < 3; ++k) {
            clockUS += 20000ULL;
            i.bsd->output.push_back(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 1200, uint8_t(k)));
            assert(i.pullOutputPackets() == kIOReturnSuccess);
            assert(tx.lastHeavyDataUS == 0);
            assert(tx.lastDataUS == savedLastDataUS);
            assert(i.device.noteTxBaCalls == 0);
            assert(i.heavyTxBurstCount == k + 1);
        }

        // Advance > 250 ms: burst window resets to 1 and does not latch.
        clockUS += 300000ULL;
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        i.bsd->output.push_back(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 1200, 0x10));
        assert(i.pullOutputPackets() == kIOReturnSuccess);
        assert(i.heavyTxBurstCount == 1);
        assert(tx.lastHeavyDataUS == 0);
        assert(tx.lastDataUS == savedLastDataUS);
        assert(i.device.noteTxBaCalls == 0);

        // Push 3 more heavy frames within 100 ms -> frame #4 latches immediately.
        for (unsigned k = 0; k < 2; ++k) {
            clockUS += 10000ULL;
            i.bsd->output.push_back(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 1200, uint8_t(0x20 + k)));
            assert(i.pullOutputPackets() == kIOReturnSuccess);
            assert(tx.lastHeavyDataUS == 0);
            assert(i.device.noteTxBaCalls == 0);
        }
        clockUS += 10000ULL;
        i.bsd->output.push_back(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 1200, 0x22));
        assert(i.pullOutputPackets() == kIOReturnSuccess);
        assert(i.heavyTxBurstCount == 4);
        assert(tx.lastHeavyDataUS == clockUS);
        assert(tx.lastDataUS == clockUS);
        assert(i.device.noteTxBaCalls == 1);

        // drain() resets burst tracker cleanly.
        i.drain();
        assert(i.heavyTxBurstCount == 0);
        assert(i.heavyTxBurstStartUS == 0);
    }

    // 2. When !heavyReceiveActive (Sidecar or AirDrop TX start), the very first
    //    >= 512 B frame latches immediately with 0 ms delay.
    {
        clockUS = 20000000ULL;
        AirportItlwmAWDLInterface i;
        dataPeer(i, peerAddr);
        i.device.awdlRadio.listener = true;
        i.device.loop.gated = true;

        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 82;
        tx.epoch = i.device.dmaEpoch;
        tx.lastDataUS = clockUS - 3000000ULL;
        tx.lastHeavyDataUS = 0;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = 0;

        i.bsd->output.push_back(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 1200, 0x30));
        assert(i.pullOutputPackets() == kIOReturnSuccess);
        assert(tx.lastHeavyDataUS == clockUS);
        assert(tx.lastDataUS == clockUS);
        assert(i.device.noteTxBaCalls == 1);
        i.drain();
    }

    assert(!allocations);
    return 0;
}
"""
        src = p112._tick_harness(main_body)
        src = src.replace(
            "void noteAWDLTXBlockAck(const uint8_t *peer,size_t bytes,bool accepted=false) {",
            "unsigned noteTxBaCalls=0;\n    void noteAWDLTXBlockAck(const uint8_t *peer,size_t bytes,bool accepted=false) {++noteTxBaCalls;",
        )
        src = src.replace(
            "uint64_t nativeDataPeerNotifications=0,nativeDataPeerLockMisses=0;",
            "friend struct AirportAWDL::Detail::InterfaceAccess;\n"
            "    uint64_t nativeDataPeerNotifications=0,nativeDataPeerLockMisses=0;\n"
            "    struct NativePeerNotifyStamp { uint8_t address[6]; uint64_t lastUS; } nativePeerNotifyCache[8]={};\n"
            "    uint8_t heavyTxBurstPeer[6]={};\n"
            "    uint64_t heavyTxBurstStartUS=0;\n"
            "    unsigned heavyTxBurstCount=0;",
        )
        self.compile_run(src)

    def test_v2511_4_receive_throttles_notify_native_peer_per_peer_50ms_without_masking_lock_miss(self):
        fixture = (support.ROOT / "tests/fixtures/awdl_native_rx.cpp").read_text().rsplit(
            "int main()", 1
        )[0]
        routines = "\n".join(
            definition("AirportItlwm/AirportItlwmAWDLInterface.cpp", name)
            for name in (
                "awdlPacket",
                "AirportItlwmAWDLInterface::recordNativeDataActivity",
                "AirportItlwmAWDLInterface::notifyNativeDataPeer",
                "AirportItlwmAWDLInterface::receive",
            )
        )
        fixture = fixture.replace(
            "assert(object == &nativeManager && lockHeld && sameAddress(address, remoteAddress));",
            "assert(object == &nativeManager && lockHeld && unicastAddress(address));",
        )
        fixture = fixture.replace(
            "struct AirportItlwmAWDLInterface {",
            "static uint64_t testNowUS = 1000000ULL;\nstruct AirportItlwmAWDLInterface {\n"
            "    friend struct AirportAWDL::Detail::InterfaceAccess;\n"
            "    struct NativePeerNotifyStamp { uint8_t address[6]; uint64_t lastUS; } nativePeerNotifyCache[8] = {};\n"
            "    uint64_t nativePeerNotifyNowUS() const { return testNowUS; }",
        )
        main_body = r"""
static Bytes ethernetFrom(const uint8_t *source, const uint8_t *destination = selfAddress) {
    Bytes bytes(14 + 40 + 20, 0);
    copyAddress(bytes.data(), destination);
    copyAddress(bytes.data() + 6, source);
    putBE16(bytes.data() + 12, 0x86dd);
    bytes[14] = 0x60;
    putBE16(bytes.data() + 18, 20);
    bytes[20] = 6; bytes[21] = 64;
    for (size_t i = 22; i < bytes.size(); ++i) bytes[i] = uint8_t(i);
    return bytes;
}

int main() {
    reset();
    AirportItlwmAWDLInterface iface;
    const uint8_t peerA[6] = {2, 0, 0, 0, 0, 0x10};
    const uint8_t peerB[6] = {2, 0, 0, 0, 0, 0x20};

    // 1. First frame from Peer A notifies immediately.
    testNowUS = 1000000ULL;
    auto ethA = ethernetFrom(peerA);
    AirportItlwmAWDLInterface::receive(&iface, view(ethA));
    assert(iface.rxDelivered == 1 && iface.storage.inputs == 1);
    assert(iface.nativeDataPeerNotifications == 1 && nativeCalls == 1 && lockCalls == 1);

    // 2. 19 burst frames from Peer A within 50 ms skip notifyNativeDataPeer completely
    //    while delivering every packet to bsd.
    for (unsigned k = 1; k < 20; ++k) {
        testNowUS = 1000000ULL + uint64_t(k) * 2500ULL; // +2.5 ms .. +47.5 ms
        AirportItlwmAWDLInterface::receive(&iface, view(ethA));
    }
    assert(iface.rxDelivered == 20 && iface.storage.inputs == 20);
    assert(iface.nativeDataPeerNotifications == 1 && nativeCalls == 1 && lockCalls == 1);

    // 3. Peer B is tracked independently and notifies immediately at t + 10 ms.
    testNowUS = 1010000ULL;
    auto ethB = ethernetFrom(peerB);
    AirportItlwmAWDLInterface::receive(&iface, view(ethB));
    assert(iface.rxDelivered == 21 && iface.storage.inputs == 21);
    assert(iface.nativeDataPeerNotifications == 2 && nativeCalls == 2 && lockCalls == 2);

    // 4. At t + 50 ms, Peer A's throttle window expires and notifies once more.
    testNowUS = 1050000ULL;
    AirportItlwmAWDLInterface::receive(&iface, view(ethA));
    assert(iface.nativeDataPeerNotifications == 3 && nativeCalls == 3 && lockCalls == 3);

    // 5. Lock contention miss does NOT update the 50 ms cache stamp, so the next frame retries.
    testNowUS = 1100000ULL;
    lockPermitted = false;
    AirportItlwmAWDLInterface::receive(&iface, view(ethA));
    assert(iface.nativeDataPeerLockMisses == 1);
    assert(iface.nativeDataPeerNotifications == 3 && nativeCalls == 3 && lockCalls == 4);

    testNowUS = 1101000ULL;
    lockPermitted = true;
    AirportItlwmAWDLInterface::receive(&iface, view(ethA));
    assert(iface.nativeDataPeerNotifications == 4 && nativeCalls == 4 && lockCalls == 5);

    // 6. LRU eviction across > 8 peers stays bounded and leaks zero mbufs.
    for (uint8_t p = 1; p <= 10; ++p) {
        const uint8_t peerN[6] = {2, 0, 0, 0, 1, p};
        auto ethN = ethernetFrom(peerN);
        testNowUS = 2000000ULL + uint64_t(p) * 1000ULL;
        AirportItlwmAWDLInterface::receive(&iface, view(ethN));
    }
    assert(iface.nativeDataPeerNotifications == 14 && nativeCalls == 14);
    assert(outstanding == 0 && !lockHeld);
    return 0;
}
"""
        src = "#define DEBUG 0\n" + fixture.replace("// PRODUCTION", routines) + main_body
        self.compile_run(src)


if __name__ == "__main__":
    unittest.main()
