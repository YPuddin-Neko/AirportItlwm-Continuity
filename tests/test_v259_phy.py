"""HAL regressions for AWDL TX BlockAck stall recovery, light-TX width stability,
infra-channel hold, and Enabling/Retiring small-ACK bypass.
"""
import unittest

import test_awdl_preview91 as p91
import test_regressions as support


class V259PhyRegressions(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v259_1_txba_stall_watchdog_survives_cyclic_unpauses(self):
        extra_ba = r"""
int main() {
    // 1. Queued frames cycling pause -> unpause every 350 ms without completions
    //    must preserve lastProgressUS and trip the 2.0 s stall watchdog.
    ItlIwx d;
    auto r = txPeer(d);
    prepareTX(d, r);
    agreeTX(d);
    auto &tx = d.awdlRadio.blockAckTX;
    assert(tx.paused);

    Packet pkts[13];
    d.com.txq[tx.queue].queued = 13;
    for (unsigned i = 0; i < 13; ++i)
        d.com.txq[tx.queue].data[i].m = &pkts[i];

    const uint64_t initialProgress = tx.lastProgressUS;
    for (unsigned cycle = 0; cycle < 5; ++cycle) {
        nowUS += 350000;
        d.awdlPeers.peers[0].lastSeenUS = nowUS;
        d.awdlPeers.peers[0].htCapabilitiesReceivedUS = nowUS;
        uint64_t end = nowUS + 300000;
        assert(!d.setAWDLTXWindow(grant, &end));
        assert(!tx.paused);
        assert(tx.lastProgressUS == initialProgress);
        d.serviceAWDLTXBlockAck();
        assert(tx.phase == TXBlockAckQueue::Agreed);
        assert(d.awdlRadio.blockAckTXStats.retireStalls == 0);

        end = 0;
        assert(!d.setAWDLTXWindow(grant, &end));
        assert(tx.paused);
    }

    // Crossing 2.0 s unpaused triggers retirement on the very next unpaused check.
    nowUS += 350000; // total 2.10 s since initialProgress
    d.awdlPeers.peers[0].lastSeenUS = nowUS;
    d.awdlPeers.peers[0].htCapabilitiesReceivedUS = nowUS;
    uint64_t end = nowUS + 300000;
    assert(!d.setAWDLTXWindow(grant, &end));
    assert(!tx.paused);
    assert(tx.lastProgressUS == initialProgress);
    d.serviceAWDLTXBlockAck();
    assert(tx.phase == TXBlockAckQueue::Retiring);
    assert(d.awdlRadio.blockAckTXStats.retireStalls == 1);

    d.com.txq[tx.queue].queued = 0;
    for (unsigned i = 0; i < 13; ++i)
        d.com.txq[tx.queue].data[i].m = nullptr;
    assert(!d.clearAWDLBlockAck());

    // 2. Empty queue unpause refreshes lastProgressUS cleanly.
    ItlIwx d2;
    auto r2 = txPeer(d2);
    prepareTX(d2, r2);
    agreeTX(d2);
    auto &tx2 = d2.awdlRadio.blockAckTX;
    assert(tx2.paused && d2.com.txq[tx2.queue].queued == 0);
    nowUS += 2500000;
    d2.awdlPeers.peers[0].lastSeenUS = nowUS;
    d2.awdlPeers.peers[0].htCapabilitiesReceivedUS = nowUS;
    uint64_t end2 = nowUS + 60000;
    assert(!d2.setAWDLTXWindow(grant, &end2));
    assert(!tx2.paused && tx2.lastProgressUS == nowUS);
    d2.serviceAWDLTXBlockAck();
    assert(tx2.phase == TXBlockAckQueue::Agreed);
    assert(d2.awdlRadio.blockAckTXStats.retireStalls == 0);
    assert(!d2.clearAWDLBlockAck());
    return 0;
}
"""
        self.compile_run(p91._build_ba_harness(extra_ba))

    def test_v259_2_light_rx_airdrop_zero_tlc_thrash_and_heavy_tx_80mhz_promotion(self):
        extra_ba = r"""
int main() {
    ItlIwx d;
    auto r = txPeer(d);
    d.tlcVersion = 4;
    d.awdlRadio.channel = 149;
    d.awdlRadio.widthMHz = 80;
    d.awdlRadio.infraChannel = 48;
    d.mimo = true; d.txAnt = 3; d.rxAnt = 3;
    auto &p = d.awdlPeers.peers[0];
    p.metadata.fields |= AirportAWDL::HTCapabilities;
    p.metadata.rxHTMcs = 0xff;
    p.metadata.rxHTMcs2 = 0xff;
    p.metadata.htCapabilities = AirportAWDL::HTCapLDPC | AirportAWDL::HTCapSGI20 | AirportAWDL::HTCapSGI40;
    p.htCapabilitiesReceivedUS = nowUS;
    p.haveSync = p.haveSequence = true;
    p.syncReceivedUS = p.sequenceReceivedUS = nowUS;
    p.sync.presenceMode = 4; p.sync.windowPeriodTU = 16; p.sync.nextWindowTU = 64;
    p.sequence.count = 16; p.sequence.fill = 0xffff; p.sequence.step = 3; p.sequence.encoding = 3;

    const uint8_t sched[16] = {149,149,149,149,149,149,48,48,6,149,149,149,149,149,48,48};
    for (unsigned s = 0; s < 16; ++s) {
        p.sequence.channel[s] = sched[s];
        p.sequence.flags[s] = sched[s] == 149 ? 128 : (sched[s] == 48 ? 115 : 81);
    }
    p.sync.windowCounter = 0;

    // Active heavy RX with no heavy TX keeps awdlTXWidth at 20 MHz so 149 <-> 48 incurs zero TLC resets.
    d.awdlRadio.lastHeavyRXPayloadUS = nowUS;
    prepareTX(d, r);
    agreeTX(d);
    auto &tx = d.awdlRadio.blockAckTX;
    assert(tx.widthMHz == 20);
    assert(d.awdlRadio.blockAckTXStats.tlcConfigs == 1);

    for (unsigned cycle = 0; cycle < 5; ++cycle) {
        // Slot 0: Ch 149 @ 80 MHz
        nowUS += 50000;
        p.sync.windowCounter = 0;
        p.lastSeenUS = p.syncReceivedUS = p.sequenceReceivedUS = p.htCapabilitiesReceivedUS = nowUS;
        d.awdlRadio.lastHeavyRXPayloadUS = nowUS;
        d.awdlRadio.channel = 149;
        d.awdlRadio.widthMHz = 80;
        uint64_t end = nowUS + 300000;
        assert(d.awdlTXWidth(nowUS) == 20);
        assert(!d.setAWDLTXWindow(grant, &end));
        assert(!tx.paused && tx.widthMHz == 20);
        assert(d.awdlRadio.blockAckTXStats.tlcConfigs == 1);

        // Slot 6: 149@80 -> 48@20 pause + downgradeAWDLTXRates(20, 48) is a zero-command no-op.
        assert(!d.closeAWDLListenerWindow());
        assert(!d.downgradeAWDLTXRates(20, 48));
        assert(d.awdlRadio.blockAckTXStats.tlcConfigs == 1);
        d.awdlRadio.channel = 48;
        d.awdlRadio.widthMHz = 20;
        p.sync.windowCounter = 24;
        end = nowUS + 100000;
        assert(!d.setAWDLTXWindow(grant, &end));
        assert(tx.paused && tx.widthMHz == 20);
        assert(d.awdlRadio.blockAckTXStats.tlcConfigs == 1);

        // Slot 8: Ch 6 @ 20 MHz
        d.awdlRadio.channel = 6;
        d.awdlRadio.widthMHz = 20;
        p.sync.windowCounter = 32;
        assert(!d.setAWDLTXWindow(grant, &end));
        assert(tx.paused && tx.widthMHz == 20);
        assert(d.awdlRadio.blockAckTXStats.tlcConfigs == 1);
    }

    // Heavy TX immediately promotes to 80 MHz on Ch 149 and preserves 80 -> 20 downgrade on shrink.
    nowUS += 50000;
    p.sync.windowCounter = 0;
    p.lastSeenUS = p.syncReceivedUS = p.sequenceReceivedUS = p.htCapabilitiesReceivedUS = nowUS;
    d.awdlRadio.channel = 149;
    d.awdlRadio.widthMHz = 80;
    tx.lastHeavyDataUS = nowUS;
    assert(d.awdlRadio.heavyTransmitActive(nowUS));
    assert(d.awdlTXWidth(nowUS) == 80);
    uint64_t end = nowUS + 300000;
    assert(!d.setAWDLTXWindow(grant, &end));
    assert(!tx.paused && tx.widthMHz == 80);
    assert(d.awdlRadio.blockAckTXStats.tlcConfigs == 2);

    assert(!d.closeAWDLListenerWindow());
    assert(!d.downgradeAWDLTXRates(20, 48));
    assert(tx.widthMHz == 20);
    assert(d.awdlRadio.blockAckTXStats.tlcConfigs == 3);

    assert(!d.clearAWDLBlockAck());
    return 0;
}
"""
        self.compile_run(p91._build_ba_harness(extra_ba))

    def test_v259_3_infra_channel_hold_for_light_tx_and_unpause_for_heavy_tx_and_rtg(self):
        extra_ba = r"""
int main() {
    ItlIwx d;
    auto r = txPeer(d);
    d.tlcVersion = 4;
    d.awdlRadio.channel = 48;
    d.awdlRadio.widthMHz = 20;
    d.awdlRadio.infraChannel = 48;
    d.mimo = true; d.txAnt = 3; d.rxAnt = 3;
    auto &p = d.awdlPeers.peers[0];
    p.metadata.fields |= AirportAWDL::HTCapabilities;
    p.metadata.rxHTMcs = 0xff;
    p.metadata.rxHTMcs2 = 0xff;
    p.metadata.htCapabilities = AirportAWDL::HTCapLDPC | AirportAWDL::HTCapSGI20 | AirportAWDL::HTCapSGI40;
    p.htCapabilitiesReceivedUS = nowUS;
    p.haveSync = p.haveSequence = true;
    p.syncReceivedUS = p.sequenceReceivedUS = nowUS;
    p.sync.presenceMode = 4; p.sync.windowPeriodTU = 16; p.sync.nextWindowTU = 64;
    p.sequence.count = 16; p.sequence.fill = 0xffff; p.sequence.step = 3; p.sequence.encoding = 3;

    const uint8_t sched[16] = {149,149,149,149,149,149,48,48,6,149,149,149,149,149,48,48};
    for (unsigned s = 0; s < 16; ++s) {
        p.sequence.channel[s] = sched[s];
        p.sequence.flags[s] = sched[s] == 149 ? 128 : (sched[s] == 48 ? 115 : 81);
    }
    p.sync.windowCounter = 24; // Slot 6 (Ch 48)
    prepareTX(d, r);
    agreeTX(d);
    auto &tx = d.awdlRadio.blockAckTX;

    // 1. Light TX on infraChannel 48 stays paused while peer shares Ch 149.
    uint64_t end = nowUS + 100000;
    assert(!d.setAWDLTXWindow(grant, &end));
    assert(tx.paused && tx.windowEndUS == 0);

    // 2. Light TX on non-infra Ch 149 opens normally.
    d.awdlRadio.channel = 149;
    d.awdlRadio.widthMHz = 80;
    p.sync.windowCounter = 0;
    assert(!d.setAWDLTXWindow(grant, &end));
    assert(!tx.paused && tx.windowEndUS == end);

    // 3. Heavy TX (Sidecar) on infraChannel 48 opens normally.
    assert(!d.closeAWDLListenerWindow());
    d.awdlRadio.channel = 48;
    d.awdlRadio.widthMHz = 20;
    p.sync.windowCounter = 24;
    tx.lastHeavyDataUS = nowUS;
    assert(!d.setAWDLTXWindow(grant, &end));
    assert(!tx.paused && tx.windowEndUS == end);

    // 4. LLW realtime (FaceTime RTG) on infraChannel 48 opens normally even without heavy TX.
    assert(!d.closeAWDLListenerWindow());
    tx.lastHeavyDataUS = 0;
    d.awdlRadio.llwRealtime = true;
    assert(!d.setAWDLTXWindow(grant, &end));
    assert(!tx.paused && tx.windowEndUS == end);

    // 5. Peer with only infraChannel 48 (no other 5 GHz channel) opens normally for light TX.
    assert(!d.closeAWDLListenerWindow());
    d.awdlRadio.llwRealtime = false;
    for (unsigned s = 0; s < 16; ++s) {
        p.sequence.channel[s] = 48;
        p.sequence.flags[s] = 115;
    }
    assert(!d.setAWDLTXWindow(grant, &end));
    assert(!tx.paused && tx.windowEndUS == end);

    assert(!d.clearAWDLBlockAck());
    return 0;
}
"""
        self.compile_run(p91._build_ba_harness(extra_ba))

    def test_v259_4_transmit_awdl_light_rx_ack_bypass_during_enabling_and_retiring(self):
        extra_radio = r"""
static Packet makeSmallPeerPacket(size_t ethSize) {
    std::vector<uint8_t> ethernet(ethSize, 0);
    memcpy(ethernet.data(), self, 6);
    ethernet[5] = 2;
    memcpy(ethernet.data() + 6, self, 6);
    ethernet[12] = 0x86; ethernet[13] = 0xdd; ethernet[14] = 0x60;
    AirportAWDL::putBE16(ethernet.data() + 18, uint16_t(ethSize - 54));
    Packet p;
    p.size = p.total = AirportAWDL::dataFromEthernet(
        ethernet.data(), ethernet.size(), p.bytes, sizeof(p.bytes), 100, 321);
    assert(p.size > 24);
    return p;
}

int main() {
    using AirportAWDL::TXBlockAckQueue;
    ItlIwx d;
    setupPeerTX(d);
    auto &tx = d.awdlRadio.blockAckTX;
    const int mgmtQ = d.awdlRadio.queue;

    Packet sent[2];
    unsigned sentCount = 0;
    for (auto phase : {TXBlockAckQueue::Enabling, TXBlockAckQueue::Retiring}) {
        tx.phase = phase;

        // Without recent heavy RX, small packets are still held with EAGAIN.
        d.awdlRadio.lastHeavyRXPayloadUS = 0;
        tx.lastHeavyDataUS = 0;
        auto p1 = makeSmallPeerPacket(120);
        assert(d.transmitAWDL(&p1, 101, clockUS + 50000) == EAGAIN);

        // With recent heavy RX and no heavy TX, small ACKs bypass to Station 3 queue.
        d.awdlRadio.lastHeavyRXPayloadUS = clockUS - 100000;
        const int beforeQueued = d.com.txq[mgmtQ].queued;
        sent[sentCount] = makeSmallPeerPacket(120);
        assert(d.transmitAWDL(&sent[sentCount], 102, clockUS + 50000) == 0);
        ++sentCount;
        assert(d.com.txq[mgmtQ].queued == beforeQueued + 1);

        // Heavy frames (>= HeavyFrameBytes + 26) are still held with EAGAIN.
        auto p3 = makeSmallPeerPacket(600);
        assert(d.transmitAWDL(&p3, 103, clockUS + 50000) == EAGAIN);

        // If heavy TX is active, even small frames remain ordered behind TXBA.
        tx.lastHeavyDataUS = clockUS;
        auto p4 = makeSmallPeerPacket(120);
        assert(d.transmitAWDL(&p4, 104, clockUS + 50000) == EAGAIN);
        tx.lastHeavyDataUS = 0;
    }

    finishPeerTX(d);
    return 0;
}
"""
        self.compile_run(p91._build_radio_harness(extra_radio))


if __name__ == "__main__":
    unittest.main()
