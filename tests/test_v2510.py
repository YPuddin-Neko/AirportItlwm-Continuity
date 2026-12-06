# SPDX-License-Identifier: GPL-2.0-or-later
import unittest

import test_awdl_preview112 as p112
import test_awdl_preview115_llw as p115
import test_regressions as support


class V2510AWDLThroughputTests(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v2510_agreed_pure_rx_small_ack_bypass_and_infra_hold(self):
        main_body = r"""
int main() {
    const uint8_t peerAddr[] = {2, 0, 0, 0, 0, 9};

    auto configureSchedule = [&](AirportItlwmAWDLInterface &i, uint16_t activeChan,
                                 uint16_t infraChan, bool peerShares149) {
        dataPeer(i, peerAddr);
        i.device.awdlRadio.listener = true;
        i.device.loop.gated = true;
        i.device.awdlRadio.infraChannel = infraChan;
        i.nextActionUS = i.nextMIFUS = clockUS + 10000000ULL;

        auto *peer = i.device.awdlPeers.find(peerAddr, clockUS);
        assert(peer);
        for (unsigned s = 0; s < 16; ++s) {
            i.sync.channels[s] = activeChan;
            i.sync.channelClasses[s] = (activeChan == 149) ? 128 : 0;
            peer->sequence.channel[s] = activeChan;
            peer->sequence.flags[s] = (activeChan == 149) ? 128 : 0;
        }
        if (peerShares149 && activeChan != 149) {
            i.sync.channels[1] = 149;
            i.sync.channelClasses[1] = 128;
            peer->sequence.channel[1] = 149;
            peer->sequence.flags[1] = 128;
        }
        peer->sequence.count = 16;
        peer->haveSequence = true;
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
        assert(i.device.awdlRadio.channel == activeChan);
    };

    // 1. In Agreed with Station 4 paused and queued == 0, pure-RX tiny (< 512 B) ACKs
    //    bypass Station 4 onto Station 3 on Ch 149 in both drainPendingData() and tick(),
    //    and pullOutputPackets() does not refresh tx.lastDataUS.
    for (int useTick : {0, 1}) {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        configureSchedule(i, 149, 48, true);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 51;
        tx.epoch = i.device.dmaEpoch;
        tx.lastDataUS = clockUS - 3000000ULL;
        tx.lastHeavyDataUS = 0;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        i.device.com.txq[3].queued = 0;

        const uint64_t savedLastDataUS = tx.lastDataUS;
        i.bsd->output.push_back(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 99, 0x11));
        assert(i.pullOutputPackets() == kIOReturnSuccess);
        assert(tx.lastDataUS == savedLastDataUS);

        if (useTick) i.tick();
        else i.drainPendingData();
        assert(i.device.data == 1 && i.pendingCount == 0);
        assert(tx.paused);

        // Heavy (>= 512 B) frames still require Station 4 (held while paused) and refresh lastDataUS.
        i.bsd->output.push_back(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 1200, 0x22));
        assert(i.pullOutputPackets() == kIOReturnSuccess);
        assert(tx.lastDataUS > savedLastDataUS);
        assert(tx.lastHeavyDataUS > 0);
        i.drainPendingData();
        assert(i.device.data == 1 && i.pendingCount == 1);
        i.drain();
    }

    // 2. On infraChannel (Ch 48) and social Ch 6, pure-RX tiny ACKs hold when both local and
    //    peer share Ch 149, avoiding off-channel ACK loss on AP coexistence slots.
    for (uint16_t offChan : {uint16_t(48), uint16_t(6)}) {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        configureSchedule(i, offChan, 48, true);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 52;
        tx.epoch = i.device.dmaEpoch;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        i.device.com.txq[3].queued = 0;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 99, 0x33));
        i.drainPendingData();
        assert(i.device.data == 0 && i.pendingCount == 1);
        i.tick();
        assert(i.device.data == 0 && i.pendingCount == 1);
        i.drain();
    }

    // 3. A Ch-48-only peer (no other shared 5 GHz channel) still transmits pure-RX tiny ACKs on Ch 48.
    {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        configureSchedule(i, 48, 48, false);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 53;
        tx.epoch = i.device.dmaEpoch;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        i.device.com.txq[3].queued = 0;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 99, 0x44));
        i.drainPendingData();
        assert(i.device.data == 1 && i.pendingCount == 0);
        i.drain();
    }

    // 4. Non-empty Station 4 ring (queued > 0) or active heavy TX disables the Agreed bypass.
    for (int mode : {0, 1}) {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        configureSchedule(i, 149, 48, true);
        auto &tx = i.device.awdlRadio.blockAckTX;
        tx.configured = true;
        tx.phase = TXBlockAckQueue::Agreed;
        tx.enabled = true;
        tx.paused = true;
        tx.queue = 3;
        tx.window = 64;
        tx.cookie = 54;
        tx.epoch = i.device.dmaEpoch;
        copyAddress(tx.peer, peerAddr);
        i.device.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000ULL;
        if (mode == 0) i.device.com.txq[3].queued = 1;
        else tx.lastHeavyDataUS = clockUS - 50000ULL;

        i.enqueue(sizedIPv6UDP(i.address.octet, peerAddr, 5000, 99, 0x55));
        i.drainPendingData();
        assert(i.device.data == 0 && i.pendingCount == 1);
        i.device.com.txq[3].queued = 0;
        i.drain();
    }

    assert(!allocations);
    return 0;
}
"""
        self.compile_run(p112._tick_harness(main_body))

    def test_v2510_scoped_wide_rate_clamp_preserves_vht80_for_airdrop_and_clamps_facetime(self):
        tick_src = p115._tick_harness(r"""
struct WireSummary {
    bool hasTLV7 = false;
    bool hasTLV17 = false;
    uint16_t htCap = 0;
};

static WireSummary scanWire(const std::vector<uint8_t> &mpdu) {
    assert(mpdu.size() >= 40 && mpdu[0] == 0xd0);
    WireSummary out = {};
    for (size_t at = 40; at < mpdu.size();) {
        assert(mpdu.size() - at >= 3);
        const uint8_t t = mpdu[at];
        const size_t len = le16(mpdu.data() + at + 1);
        assert(len <= mpdu.size() - at - 3);
        const uint8_t *val = mpdu.data() + at + 3;
        if (t == 7 && len >= 7) {
            out.hasTLV7 = true;
            out.htCap = le16(val + 2);
        } else if (t == 17) {
            out.hasTLV17 = true;
        }
        at += 3 + len;
    }
    return out;
}

static void appendTLVVec(std::vector<uint8_t> &v, uint8_t type, const void *data, size_t len) {
    const size_t off = v.size();
    v.resize(off + 3 + len);
    v[off] = type;
    putLE16(v.data() + off + 1, uint16_t(len));
    if (len) memcpy(v.data() + off + 3, data, len);
}

int main() {
    struct Scenario {
        bool llwParams;
        bool llwRealtime;
        uint32_t rtMask;
        uint32_t wideFaults;
        bool expectClamp;
    };
    const Scenario scenarios[] = {
        // Idle / discovery: full VHT80 + HT40|SGI40
        {false, false, 0U, 0U, false},
        // AirDrop realtime registration (bit 4): full VHT80 + HT40|SGI40
        {false, false, (1U << 4U), 0U, false},
        // Sidecar realtime registration (bit 0): full VHT80 + HT40|SGI40
        {false, false, (1U << 0U), 0U, false},
        // FaceTime / Continuity Camera (bit 1): clamped to 20 MHz
        {false, false, (1U << 1U), 0U, true},
        // AirPlay / Screen (bit 2): clamped to 20 MHz
        {false, false, (1U << 2U), 0U, true},
        // LLW realtime peer (bit 3): clamped to 20 MHz
        {false, false, (1U << 3U), 0U, true},
        // Active llwParamsEnabled: clamped to 20 MHz
        {true, false, 0U, 0U, true},
        // Active llwRealtime: clamped to 20 MHz
        {false, true, 0U, 0U, true},
        // Wide circuit breaker tripped: clamped to 20 MHz
        {false, false, 0U, 2U, true},
    };

    const uint8_t peerAddr[6] = {2, 0, 0, 0, 0, 0xa2};
    for (const auto &sc : scenarios) {
        clockUS = 10000000ULL;
        AirportItlwmAWDLInterface i;
        dataPeer(i, peerAddr);
        i.device.loop.gated = true;
        i.device.awdlRadio.listener = true;
        i.device.awdlRadio.ready = true;
        i.running = true;
        i.llwActive = sc.llwParams;
        i.llwParamsEnabled = sc.llwParams;
        i.device.awdlRadio.llwRealtime = sc.llwRealtime;
        i.device.awdlRadio.realtimeSessionMask = sc.rtMask;
        i.device.awdlRadio.fwHealth.wideFaultCount = sc.wideFaults;

        for (unsigned s = 0; s < 16; ++s) {
            i.sync.channels[s] = 149;
            i.sync.channelClasses[s] = 128;
        }
        auto *peer = i.device.awdlPeers.find(peerAddr, clockUS);
        assert(peer);
        for (unsigned s = 0; s < 16; ++s) {
            peer->sequence.channel[s] = 149;
            peer->sequence.flags[s] = 128;
        }
        i.sync.epochCounter = 0;
        i.sync.epochUS = clockUS;
        peer->sync.nextWindowTU = 64;
        peer->syncReceivedUS = clockUS;
        peer->nativeCached = true;

        std::vector<uint8_t> oobPayload;
        uint8_t el24[40] = {};
        copyAddress(el24, i.address.octet);
        copyAddress(el24 + 6, i.address.octet);
        putLE32(el24 + 20, 500);
        putLE32(el24 + 24, 500);
        appendTLVVec(oobPayload, 24, el24, sizeof(el24));
        uint8_t dp12[15] = {0x24, 0x8f, 'Z', 'Z', 0, 0x04, 0};
        copyAddress(dp12 + 7, i.address.octet);
        appendTLVVec(oobPayload, 12, dp12, sizeof(dp12));
        const uint8_t ver21[2] = {0x93, 0x05};
        appendTLVVec(oobPayload, 21, ver21, sizeof(ver21));
        const uint8_t ht7[9] = {0x22, 0x11, 0x6f, 0x88, 0x1b, 0xff, 0xff, 0, 0};
        appendTLVVec(oobPayload, 7, ht7, sizeof(ht7));
        const uint8_t vht17[14] = {0xbf, 12, 0x92, 0x01, 0x80, 0x33, 0xfa, 0xff, 0, 0, 0xfa, 0xff, 0, 0};
        appendTLVVec(oobPayload, 17, vht17, sizeof(vht17));

        i.requested = true;
        i.sequenceConfigured = true;
        memcpy(i.frameTemplate, oobPayload.data() + 43 + 18 + 5, oobPayload.size() - (43 + 18 + 5));
        i.templateSize = oobPayload.size() - (43 + 18 + 5);

        apple80211_awdl_oob_request bcastReq = {};
        memset(bcastReq.destination, 0xff, 6);
        copyAddress(bcastReq.bssid, BSSID);
        bcastReq.flags = 6;
        bcastReq.tx_channel_map = 0xffff;
        bcastReq.data_len = uint16_t(oobPayload.size());
        bcastReq.data = oobPayload.data();
        assert(i.configureBroadcast(bcastReq, true) == kIOReturnSuccess);

        clockUS = i.sync.epochUS + 65536ULL + 5000ULL;
        i.tick();
        assert(i.nativeWindowOpen);
        i.device.broadcastFrames.clear();

        auto umiReq = umiRequest(oobPayload, 0xa2);
        assert(i.queueUnicast(umiReq) == kIOReturnSuccess);
        assert(i.configureBroadcast(bcastReq, false) == kIOReturnSuccess);

        clockUS += 1000;
        i.nextActionUS = clockUS - 1000;
        i.nextMIFUS = clockUS - 1000;
        i.tick();

        assert(i.unicastSubmitted == 1 && !i.device.lastUnicast.empty());
        WireSummary umiSum = scanWire(i.device.lastUnicast);
        assert(umiSum.hasTLV7);
        assert(umiSum.hasTLV17 == !sc.expectClamp);
        assert(umiSum.htCap == (sc.expectClamp ? (0x886f & ~0x0042) : 0x886f));

        assert(!i.device.broadcastFrames.empty());
        for (const auto &bf : i.device.broadcastFrames) {
            WireSummary bs = scanWire(bf);
            assert(bs.hasTLV7);
            assert(bs.hasTLV17 == !sc.expectClamp);
            assert(bs.htCap == (sc.expectClamp ? (0x886f & ~0x0042) : 0x886f));
        }

        i.drain();
    }

    assert(!allocations);
    return 0;
}
""")
        self.compile_run(tick_src)


if __name__ == "__main__":
    unittest.main()
