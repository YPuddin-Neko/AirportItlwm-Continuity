# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit and integration tests for v2.5.8 AWDL AirDrop and control-plane fixes:

1. Length-prefixed RFC 1042 SNAP wrapper in DataFrame.hpp (parseDataBody / parseDataMPDU /
   parseAMSDU / isUnicastPTPMPDU):
   - Unwraps aa aa 03 00 00 00 <be16 inner> before AirportAWDL::SNAP, LLW_SNAP, or LLW_APPLE_SNAP.
   - Covers exact live capture sizes (131B / 0x0061, 123B / 0x0059), full-MTU awdl0 (1500B /
     0x05dc) and llw0 (1516B / 0x05ec), 0..3 trailing pad bytes, A-MSDU subframes, and PTP.
   - Preserves plain LLW_SNAP (0x86dd) and rejects truncated, short, over-padded, or malformed frames.
2. Idle paused TXBlockAck window gating in AirportItlwmAWDLInterface::serviceTXBlockAck:
   - Paused Agreed TXBA with no queued/pending peer frames and no active receive probe stays paused
     (windowEndUS == 0) even within 1.5s of lastDataUS, preventing per-dwell TLC rate-table resets.
   - Enqueueing peer traffic, non-empty hardware queue, or active receive probe opens the window.
   - Already-unpaused mid-burst sessions retain the 1.5s hold until idle.
3. strictZeroPunchout gating and updateAvailability 0-slot suppression:
   - Generic idle unicast traffic does not trigger strictZeroPunchout on Data + Infra Idle -> Idle.
   - Active realtime/heavy media triggers strictZeroPunchout on Scan + Data, and updateAvailability
     suppresses AVAILABILITY_WINDOW_START (closing an open window with END) on nativeSequence 0 slots.
4. AirportItlwm::getCOUNTRY_CODE world-code normalization:
   - Normalizes firmware world/unset codes ("00", "X0", "ZZ", empty, null) to "ZZ" when neither
     itlwm_cc nor geo_location_cc is set, while preserving override precedence.
"""
import re
import unittest

import test_awdl_preview104 as p104
import test_awdl_preview114_llw as p114
import test_regressions as support
from test_offline import definition


class V258AwdlFixesTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v258_fix1_length_prefixed_snap_unwrap(self):
        src = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <vector>
#include "AirportItlwm/AWDL/DataFrame.hpp"

using namespace AirportAWDL;

static std::vector<uint8_t> makeIPv6(size_t totalLen, uint8_t nextHdr = 17, uint16_t dstPort = 54687) {
    assert(totalLen >= 48);
    std::vector<uint8_t> ip(totalLen, 0x22);
    ip[0] = 0x60;
    ip[1] = 0; ip[2] = 0; ip[3] = 0;
    putBE16(ip.data() + 4, uint16_t(totalLen - 40));
    ip[6] = nextHdr;
    ip[7] = 64;
    if (nextHdr == 17) {
        putBE16(ip.data() + 40, 57841);
        putBE16(ip.data() + 42, dstPort);
        putBE16(ip.data() + 44, uint16_t(totalLen - 40));
        putBE16(ip.data() + 46, 0);
    }
    return ip;
}

static std::vector<uint8_t> makeWrappedBody(const uint8_t snap8[8], bool awdlHdr,
                                            const std::vector<uint8_t> &ip,
                                            size_t padBytes = 0,
                                            int innerLenDelta = 0) {
    const size_t inner = 8 + (awdlHdr ? 8 : 0) + ip.size();
    std::vector<uint8_t> body;
    body.reserve(8 + inner + padBytes);
    body.insert(body.end(), {0xaa, 0xaa, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00});
    putBE16(body.data() + 6, uint16_t(int(inner) + innerLenDelta));
    body.insert(body.end(), snap8, snap8 + 8);
    if (awdlHdr) {
        uint8_t hdr[8] = {0x03, 0x04, 0x2a, 0x00, 0x00, 0x00, 0x86, 0xdd};
        body.insert(body.end(), hdr, hdr + 8);
    }
    body.insert(body.end(), ip.begin(), ip.end());
    body.insert(body.end(), padBytes, 0x00);
    return body;
}

static std::vector<uint8_t> makeQoSMPDU(const uint8_t da[6], const uint8_t sa[6],
                                        const std::vector<uint8_t> &body,
                                        uint8_t fc1 = 0x00, uint8_t qos0 = 0x00) {
    std::vector<uint8_t> mpdu(26, 0);
    mpdu[0] = 0x88;
    mpdu[1] = fc1;
    copyAddress(mpdu.data() + 4, da);
    copyAddress(mpdu.data() + 10, sa);
    copyAddress(mpdu.data() + 16, BSSID);
    putLE16(mpdu.data() + 22, uint16_t(77 << 4));
    mpdu[24] = qos0;
    mpdu.insert(mpdu.end(), body.begin(), body.end());
    return mpdu;
}

int main() {
    const uint8_t selfMac[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
    const uint8_t peerMac[6] = {0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee};

    // 1. Exact v2.5.7 captured frame: len=131 (26 QoS + 8 outer SNAP + 97 [0x0061] inner).
    {
        auto ip = makeIPv6(81);
        auto body = makeWrappedBody(SNAP, true, ip);
        auto mpdu = makeQoSMPDU(selfMac, peerMac, body, 0x00, 0x00);
        assert(mpdu.size() == 131);
        assert(be16(mpdu.data() + 26 + 6) == 0x0061);
        DataBatch out = {};
        assert(parseDataMPDU(mpdu.data(), mpdu.size(), out, false) == ParseResult::Valid);
        assert(out.count == 1 && !out.frames[0].lowLatency && !out.frames[0].retry);
        assert(out.frames[0].size == 81 && out.frames[0].sequence == 0x002a);
        assert(memcmp(out.frames[0].payload, ip.data(), ip.size()) == 0);
    }

    // 2. Exact v2.5.5 captured frame: len=123, fc=0x8808 (retry), inner=89 (0x0059).
    {
        auto ip = makeIPv6(73);
        auto body = makeWrappedBody(SNAP, true, ip);
        auto mpdu = makeQoSMPDU(selfMac, peerMac, body, 0x08, 0x00);
        assert(mpdu.size() == 123);
        assert(be16(mpdu.data() + 26 + 6) == 0x0059);
        DataBatch out = {};
        assert(parseDataMPDU(mpdu.data(), mpdu.size(), out, false) == ParseResult::Valid);
        assert(out.count == 1 && out.frames[0].retry && out.frames[0].size == 73);
    }

    // 3. Full-MTU awdl0 (1484B IPv6 -> inner=1500=0x05dc) and llw0 (1500B IPv6 -> inner=1516=0x05ec).
    for (size_t ipLen : {size_t(1484), size_t(1500)}) {
        auto ip = makeIPv6(ipLen);
        auto body = makeWrappedBody(SNAP, true, ip);
        auto mpdu = makeQoSMPDU(selfMac, peerMac, body);
        assert(be16(mpdu.data() + 26 + 6) == ipLen + 16);
        DataBatch out = {};
        assert(parseDataMPDU(mpdu.data(), mpdu.size(), out, false) == ParseResult::Valid);
        assert(out.count == 1 && out.frames[0].size == ipLen);
    }

    // 4. Trailing pad bytes: 0..3 accepted, 4 rejected.
    for (size_t pad = 0; pad <= 4; ++pad) {
        auto ip = makeIPv6(81);
        auto body = makeWrappedBody(SNAP, true, ip, pad);
        auto mpdu = makeQoSMPDU(selfMac, peerMac, body);
        DataBatch out = {};
        ParseResult res = parseDataMPDU(mpdu.data(), mpdu.size(), out, false);
        if (pad <= 3) {
            assert(res == ParseResult::Valid && out.count == 1 && out.frames[0].size == 81);
        } else {
            assert(res == ParseResult::Unsupported);
        }
    }

    // 5. Plain LLW_SNAP (0x86dd) preserved; wrapped LLW_SNAP & LLW_APPLE_SNAP accepted.
    {
        auto ip = makeIPv6(96);
        std::vector<uint8_t> plainBody(LLW_SNAP, LLW_SNAP + 8);
        plainBody.insert(plainBody.end(), ip.begin(), ip.end());
        auto mpdu = makeQoSMPDU(selfMac, peerMac, plainBody, 0x00, 0x07);
        DataBatch out = {};
        assert(parseDataMPDU(mpdu.data(), mpdu.size(), out, false) == ParseResult::Valid);
        assert(out.count == 1 && out.frames[0].lowLatency && out.frames[0].size == 96);
    }
    for (const uint8_t *snap : {LLW_SNAP, LLW_APPLE_SNAP}) {
        auto ip = makeIPv6(64);
        auto body = makeWrappedBody(snap, false, ip);
        auto mpdu = makeQoSMPDU(selfMac, peerMac, body, 0x00, 0x07);
        DataBatch out = {};
        assert(parseDataMPDU(mpdu.data(), mpdu.size(), out, false) == ParseResult::Valid);
        assert(out.count == 1 && out.frames[0].lowLatency && out.frames[0].size == 64);
    }

    // 6. A-MSDU containing two length-prefixed SNAP subframes.
    {
        auto ip1 = makeIPv6(80);
        auto ip2 = makeIPv6(92);
        auto b1 = makeWrappedBody(SNAP, true, ip1);
        auto b2 = makeWrappedBody(SNAP, true, ip2);
        std::vector<uint8_t> amsdu;
        auto pushSubframe = [&](const std::vector<uint8_t> &b, bool pad) {
            uint8_t hdr[14] = {};
            copyAddress(hdr, selfMac);
            copyAddress(hdr + 6, peerMac);
            putBE16(hdr + 12, uint16_t(b.size()));
            amsdu.insert(amsdu.end(), hdr, hdr + 14);
            amsdu.insert(amsdu.end(), b.begin(), b.end());
            if (pad) {
                size_t p = (4 - ((14 + b.size()) % 4)) % 4;
                amsdu.insert(amsdu.end(), p, 0);
            }
        };
        pushSubframe(b1, true);
        pushSubframe(b2, false);
        auto mpdu = makeQoSMPDU(selfMac, peerMac, amsdu, 0x00, 0x80);
        DataBatch out = {};
        assert(parseDataMPDU(mpdu.data(), mpdu.size(), out, false) == ParseResult::Valid);
        assert(out.count == 2 && out.frames[0].size == 80 && out.frames[1].size == 92);
    }

    // 7. isUnicastPTPMPDU recognizes wrapped SNAP IPv6 UDP/319 PTP frames.
    {
        auto ptpIp = makeIPv6(84, 17, 319);
        auto body = makeWrappedBody(SNAP, true, ptpIp);
        auto mpdu = makeQoSMPDU(selfMac, peerMac, body);
        assert(isUnicastPTPMPDU(mpdu.data(), mpdu.size()));
    }

    // 8. Malformed / truncated / wrong inner OUI rejections.
    {
        auto ip = makeIPv6(81);
        auto trunc = makeWrappedBody(SNAP, true, ip, 0, +4); // inner > size - 8
        auto m1 = makeQoSMPDU(selfMac, peerMac, trunc);
        DataBatch out = {};
        assert(parseDataMPDU(m1.data(), m1.size(), out, false) == ParseResult::Unsupported);

        auto shortLen = makeWrappedBody(SNAP, true, ip);
        putBE16(shortLen.data() + 6, 12); // inner < 16
        auto m2 = makeQoSMPDU(selfMac, peerMac, shortLen);
        assert(parseDataMPDU(m2.data(), m2.size(), out, false) == ParseResult::Unsupported);

        const uint8_t bogusSnap[8] = {0xaa, 0xaa, 0x03, 0x00, 0x11, 0x22, 0x08, 0x00};
        auto badOui = makeWrappedBody(bogusSnap, true, ip);
        auto m3 = makeQoSMPDU(selfMac, peerMac, badOui);
        assert(parseDataMPDU(m3.data(), m3.size(), out, false) == ParseResult::Unsupported);

        auto badIpLen = ip;
        putBE16(badIpLen.data() + 4, 999); // mismatch IPv6 payload length
        auto badIpBody = makeWrappedBody(SNAP, true, badIpLen);
        auto m4 = makeQoSMPDU(selfMac, peerMac, badIpBody);
        assert(parseDataMPDU(m4.data(), m4.size(), out, false) == ParseResult::Malformed);
    }
    return 0;
}
"""
        self.compile_run(src)

    def test_v258_fix2_idle_paused_txba_no_unpause_tlc_thrash(self):
        main_cpp = r"""
int main() {
    clockUS = 20000000ULL;
    const uint8_t peerMac[6] = {2, 0, 0, 0, 0, 77};
    const uint8_t otherMac[6] = {2, 0, 0, 0, 0, 88};

    AirportItlwmAWDLInterface i;
    dataPeer(i, peerMac);
    dataPeer(i, otherMac);
    for (auto &c : i.sync.channels) c = 44;
    i.device.baResult = 0;
    i.device.awdlRadio.listener = true;
    i.tick();
    clockUS += 4000ULL;
    i.tick();
    i.device.loop.gated = true;
    i.nextActionUS = i.nextMIFUS = clockUS + 10000000ULL;

    auto refreshAll = [&]() {
        for (unsigned k = 0; k < 2; ++k) {
            auto &p = i.device.awdlPeers.peers[k];
            for (unsigned s = 0; s < 16; ++s) { p.sequence.channel[s] = 44; p.sequence.flags[s] = 0; }
            p.lastSeenUS = p.syncReceivedUS = p.sequenceReceivedUS =
                p.electionV2ReceivedUS = p.htCapabilitiesReceivedUS = clockUS;
            p.sync.phyTxTime = p.sync.targetTxTime = uint32_t(clockUS);
            p.sync.nextWindowTU = 64;
        }
        i.sync.elect(i.device.awdlPeers, clockUS);
        for (auto &c : i.sync.channels) c = 44;
        for (auto &cls : i.sync.channelClasses) cls = 0;
        clockUS += 5000ULL;
    };
    refreshAll();

    auto &tx = i.device.awdlRadio.blockAckTX;
    tx.configured = true;
    tx.epoch = i.device.dmaEpoch;
    tx.cookie = 1;
    tx.station = BlockAckState::FirstStation;
    tx.queue = 2;
    tx.tid = 0;
    copyAddress(tx.peer, peerMac);
    tx.phase = TXBlockAckQueue::Agreed;
    tx.enabled = true;
    tx.paused = true;
    tx.lastDataUS = 0; // freshly agreed RX-only TXBA with zero outbound TX
    tx.windowEndUS = 0;

    i.device.awdlRadio.dwell.running = true;
    i.device.awdlRadio.dwell.windowEndUS = clockUS + 55000ULL;
    i.device.awdlRadio.channel = 44;
    i.device.awdlRadio.widthMHz = 20;
    i.device.awdlRadio.queue = 1;

    // 1. Paused Agreed TXBA with lastDataUS == 0, zero peer pending, zero hw queue, zero probe:
    //    MUST remain paused (windowEndUS == 0) with zero TLC/ADD_STA unpause!
    i.serviceTXBlockAck();
    assert(tx.paused && tx.windowEndUS == 0);

    // Packet for a DIFFERENT peer must still keep tx.peer paused!
    i.enqueue(sizedEthernet(i.address.octet, otherMac, 1200));
    i.serviceTXBlockAck();
    assert(tx.paused && tx.windowEndUS == 0);
    i.drain();

    // 2. Active receiveProbeUntilUS opens the window even when paused with lastDataUS == 0.
    tx.receiveProbeUntilUS = clockUS + 30000ULL;
    i.serviceTXBlockAck();
    assert(!tx.paused && tx.windowEndUS > clockUS);
    tx.receiveProbeUntilUS = 0;
    tx.paused = true;
    tx.windowEndUS = 0;

    // 3. Fresh lastDataUS (<= 1.5s) while paused immediately unpauses on slot entry (Sidecar)!
    tx.lastDataUS = clockUS - 50000ULL;
    i.serviceTXBlockAck();
    assert(!tx.paused && tx.windowEndUS > clockUS);

    // 4. After > 1.5s idle with no peer traffic, session pauses cleanly and stays paused!
    clockUS += 25ULL * 65536ULL;
    refreshAll();
    i.device.awdlRadio.dwell.running = true;
    i.device.awdlRadio.dwell.windowEndUS = clockUS + 55000ULL;
    i.serviceTXBlockAck();
    assert(tx.paused && tx.windowEndUS == 0);
    i.serviceTXBlockAck();
    assert(tx.paused && tx.windowEndUS == 0);

    // 5. Pending packet for tx.peer immediately opens the window and unpauses!
    i.enqueue(sizedEthernet(i.address.octet, peerMac, 1400));
    i.serviceTXBlockAck();
    assert(!tx.paused && tx.windowEndUS > clockUS);
    i.drain();

    // 6. Non-empty hardware TX queue on tx.queue also unpauses immediately when stale/paused.
    tx.paused = true;
    tx.windowEndUS = 0;
    i.device.com.txq[tx.queue].queued = 2;
    i.serviceTXBlockAck();
    assert(!tx.paused && tx.windowEndUS > clockUS);
    i.device.com.txq[tx.queue].queued = 0;
    return 0;
}
"""
        tick_src = p104._tick_harness(main_cpp)
        self.compile_run(tick_src)

    def test_v258_fix3_strict_zero_punchout_and_update_availability_zero_slot(self):
        # Build control + updateAvailability harness using real RadioState fields.
        src = p114._control_harness("")
        # Extend awdlRadio mock with dwell and fault/changing/stopPending flags for updateAvailability.
        src = src.replace(
            "bool ready=false, llwRealtime=false;unsigned channel=44;uint8_t widthMHz=20;uint64_t dwellStarts=0;",
            "bool ready=false, fault=false, changing=false, stopPending=false, llwRealtime=false;\n"
            "        unsigned channel=44;uint8_t widthMHz=20;uint64_t dwellStarts=0;\n"
            "        struct { bool running=false, cancelling=false, failed=false; uint64_t windowEndUS=0; } dwell;",
        )
        # Allow Controller::postMessage to record AW START (52) / AW END (53) alongside PEER_CACHE_CONTROL (51).
        src = src.replace(
            "struct Controller {\n"
            "    std::vector<apple80211_peer_cache_control> messages;\n"
            "    IOReturn result=kIOReturnSuccess;\n"
            "    PeerTable *table=nullptr;\n"
            "    unsigned calls=0;\n"
            "    IOReturn postMessage(void *target,unsigned type,void *bytes,size_t size,bool route) {\n"
            "        ++calls;\n"
            "        assert(target && type==51 && size==464 && route);\n"
            "        const auto &message=*static_cast<const apple80211_peer_cache_control *>(bytes);\n"
            "        assert(message.version==1 && (message.operation==1 || message.operation==3));\n"
            "        assert(bool(table->findCached(message.address))==(message.operation==1));\n"
            "        if(result!=kIOReturnSuccess) return result;\n"
            "        // Match the native PostOffice's copy-on-enqueue contract; no inline callback.\n"
            "        messages.push_back(message);\n"
            "        return kIOReturnSuccess;\n"
            "    }\n"
            "};",
            "enum { APPLE80211_M_AWDL_AVAILABILITY_WINDOW_START = 52,\n"
            "       APPLE80211_M_AWDL_AVAILABILITY_WINDOW_EXTENSIONS_END = 53 };\n"
            "struct apple80211_availability_window_start {\n"
            "    uint16_t aw_counter; uint8_t sync_state; uint8_t sync_master[6]; uint8_t top_master[6];\n"
            "    uint32_t timestamp_be; apple80211_channel channel;\n"
            "};\n"
            "struct apple80211_availability_window_end { uint32_t timestamp_be; };\n"
            "static inline uint32_t OSSwapHostToBigInt32(uint32_t v) { return __builtin_bswap32(v); }\n"
            "struct Controller {\n"
            "    std::vector<apple80211_peer_cache_control> messages;\n"
            "    std::vector<apple80211_availability_window_start> starts;\n"
            "    unsigned ends=0;\n"
            "    IOReturn result=kIOReturnSuccess;\n"
            "    PeerTable *table=nullptr;\n"
            "    unsigned calls=0;\n"
            "    IOReturn postMessage(void *target,unsigned type,void *bytes,size_t size,bool route) {\n"
            "        ++calls;\n"
            "        assert(target && route);\n"
            "        if (type == APPLE80211_M_AWDL_AVAILABILITY_WINDOW_START) {\n"
            "            assert(size == sizeof(apple80211_availability_window_start));\n"
            "            if (result != kIOReturnSuccess) return result;\n"
            "            starts.push_back(*static_cast<const apple80211_availability_window_start *>(bytes));\n"
            "            return kIOReturnSuccess;\n"
            "        }\n"
            "        if (type == APPLE80211_M_AWDL_AVAILABILITY_WINDOW_EXTENSIONS_END) {\n"
            "            assert(size == sizeof(apple80211_availability_window_end));\n"
            "            if (result != kIOReturnSuccess) return result;\n"
            "            ++ends;\n"
            "            return kIOReturnSuccess;\n"
            "        }\n"
            "        assert(type==51 && size==464);\n"
            "        const auto &message=*static_cast<const apple80211_peer_cache_control *>(bytes);\n"
            "        if(result!=kIOReturnSuccess) return result;\n"
            "        messages.push_back(message);\n"
            "        return kIOReturnSuccess;\n"
            "    }\n"
            "};",
        )
        # Add updateAvailability members + method to AirportItlwmAWDLInterface.
        src = src.replace(
            "    IOReturn handle(Request,void *);",
            "    unsigned pendingCount=0, inFlightCount=0;\n"
            "    bool nativeWindowOpen=false, nativeWindowClosing=false;\n"
            "    uint16_t nativeWindowCounter=0, nativeWindowPeriodTU=0, nativeWindowPresence=0;\n"
            "    uint8_t nativeWindowChannel=0;\n"
            "    uint64_t nativeWindowSerial=0, nativeWindowEndUS=0;\n"
            "    uint64_t nativeWindowStarts=0, nativeWindowEnds=0, nativeWindowErrors=0;\n"
            "    apple80211_availability_window_end nativeWindowEnd={};\n"
            "    void drain() {}\n"
            "    void updateAvailability();\n"
            "    IOReturn handle(Request,void *);",
        )
        upd_def = definition(
            "AirportItlwm/AirportItlwmAWDLInterface.cpp",
            "AirportItlwmAWDLInterface::updateAvailability",
        )
        main_cpp = upd_def + r"""
int main() {
    AirportItlwmAWDLInterface i;
    i.requested = true;
    i.device.awdlRadio.ready = true;
    i.device.ic.ic_state = IEEE80211_S_RUN;
    i.device.ic.ic_bss = &i.device.ap;
    i.device.apChannel.channel = 48;
    i.device.ap.ni_chw = 5;
    i.device.allow80 = true;

    const uint8_t peerMac[6] = {2, 0, 0, 0, 0, 22};
    auto &p = i.device.awdlPeers.peers[0];
    p.occupied = true;
    copyAddress(p.address, peerMac);
    p.lastSeenUS = mockNowUS;
    p.lastUnicastDataUS = mockNowUS - 100000ULL; // light unicast only, NOT heavy/realtime!

    auto buildSeq = [](const unsigned chans[16]) {
        apple80211_awdl_sync_channel_sequence seq = {};
        seq.version = 1; seq.pad1 = 0x03; seq.length = 16; seq.encoding = 1; seq.step_count = 3; seq.fill_channel = 0xff;
        for (unsigned n = 0; n < 16; ++n) {
            const unsigned c = chans[n];
            seq.seqs[n] = {1, c, !c ? 0U : (c == 48 ? 0x890U : (c == 6 ? 0x8aU : 0x92U))};
        }
        return seq;
    };

    const unsigned dataInfra[16] = {149,149,149,149,149,149,48,48,6,149,149,149,149,149,48,48};
    const unsigned idleChans[16] = {149,149,149,0,0,0,0,0,6,149,149,0,0,0,0,0};
    const unsigned scanData[16]  = {149,149,149,149,149,0,0,0,6,149,149,149,149,0,0,0};
    auto dataSeq = buildSeq(dataInfra);
    auto idleSeq = buildSeq(idleChans);
    auto scanSeq = buildSeq(scanData);

    i.sync.restart(149, mockNowUS);
    assert(i.handle(Request::setAWDL_SYNCHRONIZATION_CHANNEL_SEQUENCE, &dataSeq) == kIOReturnSuccess);

    // 1. Light unicast only (no llwRealtime / realtimeSessionMask / heavy TX / heavy RX):
    //    Data + Infra Idle -> Idle MUST apply immediately (no strictZeroPunchout)!
    assert(i.handle(Request::setAWDL_SYNCHRONIZATION_CHANNEL_SEQUENCE, &idleSeq) == kIOReturnSuccess);
    assert(i.sync.scanPunchoutPreservedUntilUS == 0);
    for (unsigned n = 0; n < 16; ++n)
        assert(i.sync.channels[n] == idleChans[n]);

    // 2. Active heavy TX media: Data + Infra Idle -> Scan + Data triggers strictZeroPunchout.
    i.device.awdlRadio.lastHeavyTXPayloadUS = mockNowUS - 100000ULL;
    assert(i.handle(Request::setAWDL_SYNCHRONIZATION_CHANNEL_SEQUENCE, &dataSeq) == kIOReturnSuccess);
    assert(i.handle(Request::setAWDL_SYNCHRONIZATION_CHANNEL_SEQUENCE, &scanSeq) == kIOReturnSuccess);
    assert(i.sync.scanPunchoutPreservedUntilUS == mockNowUS + 1000000ULL);
    assert(i.sync.channels[5] == 149 && i.nativeSequence.seqs[5].channel == 0);

    // 3. updateAvailability(): posts START on Slot 0 (nativeSequence=149), then closes with END
    //    and suppresses START on Slot 5 (sync.channels[5]=149, nativeSequence[5]=0)!
    const uint64_t slotUS = 16ULL * 4ULL * 1024ULL; // 65536 us
    i.sync.restart(149, mockNowUS);
    // Re-apply scan punchout after restart (restart clears scanPunchoutPreservedUntilUS).
    assert(i.handle(Request::setAWDL_SYNCHRONIZATION_CHANNEL_SEQUENCE, &dataSeq) == kIOReturnSuccess);
    assert(i.handle(Request::setAWDL_SYNCHRONIZATION_CHANNEL_SEQUENCE, &scanSeq) == kIOReturnSuccess);
    assert(i.sync.scanPunchoutPreservedUntilUS != 0);

    // Slot 0: Ch 149 @ 80 MHz -> nativeSequence[0]=149 -> posts START!
    i.device.awdlRadio.channel = 149;
    i.device.awdlRadio.widthMHz = 80;
    i.device.awdlRadio.dwell.running = true;
    i.device.awdlRadio.dwell.windowEndUS = mockNowUS + 50000ULL;
    i.updateAvailability();
    assert(i.native.starts.size() == 1 && i.native.starts[0].channel.channel == 149);
    assert(i.nativeWindowOpen && i.native.ends == 0);

    // Advance to Slot 5 (sync.channels[5]=149 preserved, nativeSequence.seqs[5].channel=0!):
    // MUST post END for Slot 0 and MUST NOT post START for Slot 5!
    mockNowUS += 5ULL * slotUS + 1000ULL;
    i.device.awdlRadio.dwell.windowEndUS = mockNowUS + 50000ULL;
    i.updateAvailability();
    assert(i.native.ends == 1 && !i.nativeWindowOpen);
    assert(i.native.starts.size() == 1);

    // Advance to Slot 8 (Ch 6 @ 20 MHz, nativeSequence[8]=6) -> posts START cleanly!
    mockNowUS += 3ULL * slotUS;
    i.device.awdlRadio.channel = 6;
    i.device.awdlRadio.widthMHz = 20;
    i.device.awdlRadio.dwell.windowEndUS = mockNowUS + 50000ULL;
    i.updateAvailability();
    assert(i.native.starts.size() == 2 && i.native.starts[1].channel.channel == 6);
    assert(i.nativeWindowOpen);
    return 0;
}
"""
        self.compile_run(src + main_cpp)

    def test_v258_fix4_get_country_code_world_normalizes_to_zz(self):
        fn = definition("AirportItlwm/AirportSTAIOCTL.cpp", "AirportItlwm::getCOUNTRY_CODE")
        src = (
            r"""
#include <cassert>
#include <cstdint>
#include <cstring>

using IOReturn = int;
enum { kIOReturnSuccess = 0, kIOReturnError = 1 };
enum { APPLE80211_VERSION = 1 };

struct OSObject {};
struct apple80211_country_code_data {
    uint32_t version;
    uint8_t cc[3];
};

static char gBootArgCC[3] = {};
static bool PE_parse_boot_argn(const char *name, void *buf, int len) {
    assert(strcmp(name, "itlwm_cc") == 0 && len == 3);
    if (!gBootArgCC[0]) return false;
    memcpy(buf, gBootArgCC, 3);
    return true;
}

struct DriverInfo {
    const char *fwCC = nullptr;
    const char *getFirmwareCountryCode() { return fwCC; }
};
struct HalService {
    DriverInfo info;
    DriverInfo *getDriverInfo() { return &info; }
};
struct AirportItlwm {
    HalService hal;
    HalService *fHalService = &hal;
    char geo_location_cc[3] = {};
    IOReturn getCOUNTRY_CODE(OSObject *object, struct apple80211_country_code_data *cd);
};

"""
            + fn
            + r"""

static void check(AirportItlwm &drv, const char *fw, const char *geo, const char *boot, const char *expected) {
    drv.hal.info.fwCC = fw;
    memset(drv.geo_location_cc, 0, sizeof(drv.geo_location_cc));
    if (geo) strncpy(drv.geo_location_cc, geo, sizeof(drv.geo_location_cc));
    memset(gBootArgCC, 0, sizeof(gBootArgCC));
    if (boot) strncpy(gBootArgCC, boot, sizeof(gBootArgCC));
    apple80211_country_code_data cd = {};
    assert(drv.getCOUNTRY_CODE(nullptr, &cd) == kIOReturnSuccess);
    assert(cd.version == APPLE80211_VERSION);
    assert(strncmp(reinterpret_cast<const char *>(cd.cc), expected, 2) == 0);
}

int main() {
    AirportItlwm drv;
    // World / unset firmware codes normalize to "ZZ" when no override or geo code is present.
    check(drv, "00", nullptr, nullptr, "ZZ");
    check(drv, "X0", nullptr, nullptr, "ZZ");
    check(drv, "ZZ", nullptr, nullptr, "ZZ");
    check(drv, "",   nullptr, nullptr, "ZZ");
    check(drv, nullptr, nullptr, nullptr, "ZZ");

    // Geo location takes precedence over world firmware code.
    check(drv, "00", "CN", nullptr, "CN");
    check(drv, "X0", "US", nullptr, "US");

    // Confirmed firmware country takes precedence over geo location.
    check(drv, "CN", "US", nullptr, "CN");

    // Boot-arg override takes precedence over both firmware and geo location.
    check(drv, "CN", "US", "JP", "JP");
    check(drv, "00", nullptr, "DE", "DE");

    // Null output pointer rejected cleanly.
    assert(drv.getCOUNTRY_CODE(nullptr, nullptr) == kIOReturnError);
    return 0;
}
"""
        )
        self.compile_run(src)


if __name__ == "__main__":
    unittest.main()
