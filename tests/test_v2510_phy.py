"""HAL regressions for pure-RX Agreed small-ACK Station 3 bypass,
standard 802.11e EDCA on AWDL MAC 1, and active RXBA idle-retire protection.
"""
import unittest

import test_awdl_preview91 as p91
import test_regressions as support


class V2510PhyRegressions(unittest.TestCase):
    compile_run = support.Regressions.compile_run

    def test_v2510_1_agreed_pure_rx_small_ack_bypass_to_station3_and_ordering_guards(self):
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
    const int baQ = tx.queue;
    assert(tx.phase == TXBlockAckQueue::Agreed && d.com.txq[baQ].queued == 0);

    Packet sent[8];
    unsigned idx = 0;

    // 1. Agreed + empty BA queue + recent heavy RX + !heavyTX: small ACK bypasses to Station 3
    //    even while Station 4 is paused, and does NOT refresh tx.lastDataUS.
    const uint64_t staleTxDataUS = clockUS - 3000000;
    tx.lastDataUS = staleTxDataUS;
    tx.lastHeavyDataUS = 0;
    tx.paused = true;
    d.awdlRadio.lastHeavyRXPayloadUS = clockUS - 50000;

    sent[idx] = makeSmallPeerPacket(120);
    assert(d.transmitAWDL(&sent[idx], 201, clockUS + 50000) == 0);
    ++idx;
    assert(d.com.txq[mgmtQ].queued == 1 && d.com.txq[baQ].queued == 0);
    assert(tx.lastDataUS == staleTxDataUS);

    // Same bypass when Station 4 is unpaused with an empty BA queue.
    tx.paused = false;
    sent[idx] = makeSmallPeerPacket(120);
    assert(d.transmitAWDL(&sent[idx], 202, clockUS + 50000) == 0);
    ++idx;
    assert(d.com.txq[mgmtQ].queued == 2 && d.com.txq[baQ].queued == 0);
    assert(tx.lastDataUS == staleTxDataUS);

    // 2. Heavy frame (>= HeavyFrameBytes + 26) still routes to Station 4 and refreshes tx.lastDataUS.
    sent[idx] = makeSmallPeerPacket(600);
    assert(d.transmitAWDL(&sent[idx], 203, clockUS + 50000) == 0);
    ++idx;
    assert(d.com.txq[baQ].queued == 1 && d.com.txq[mgmtQ].queued == 2);
    assert(tx.lastDataUS == clockUS);

    // 3. While Station 4 has queued frames, small frames stay ordered behind them on Station 4.
    tx.lastHeavyDataUS = 0;
    sent[idx] = makeSmallPeerPacket(120);
    assert(d.transmitAWDL(&sent[idx], 204, clockUS + 50000) == 0);
    ++idx;
    assert(d.com.txq[baQ].queued == 2 && d.com.txq[mgmtQ].queued == 2);

    // Reclaim the 2 Station 4 frames.
    peerTXReport(d);
    assert(d.com.txq[baQ].queued == 0);

    // 4. Active heavy TX routes even small frames through Station 4.
    tx.lastHeavyDataUS = clockUS;
    sent[idx] = makeSmallPeerPacket(120);
    assert(d.transmitAWDL(&sent[idx], 205, clockUS + 50000) == 0);
    ++idx;
    assert(d.com.txq[baQ].queued == 1 && d.com.txq[mgmtQ].queued == 2);
    peerTXReport(d);
    assert(d.com.txq[baQ].queued == 0);

    // 5. Without recent heavy RX, small frames route through Station 4 normally.
    tx.lastHeavyDataUS = 0;
    d.awdlRadio.lastHeavyRXPayloadUS = 0;
    sent[idx] = makeSmallPeerPacket(120);
    assert(d.transmitAWDL(&sent[idx], 206, clockUS + 50000) == 0);
    ++idx;
    assert(d.com.txq[baQ].queued == 1 && d.com.txq[mgmtQ].queued == 2);
    peerTXReport(d);
    assert(d.com.txq[baQ].queued == 0);

    finishPeerTX(d);
    return 0;
}
"""
        self.compile_run(p91._build_radio_harness(extra_radio))

    def test_v2510_2_awdl_mac_80211e_edca_params(self):
        extra_radio = r"""
int main() {
    ItlIwx d;
    clockUS = 10000000;
    assert(!d.startAWDLRadio(self));
    assert(!d.macCommands.empty());
    const auto &cmd = d.macCommands.back();
    const uint16_t expectedMin[4] = {15, 15, 7, 3};
    const uint16_t expectedMax[4] = {1023, 1023, 15, 7};
    const uint8_t expectedAifsn[4] = {7, 3, 2, 2};
    const uint8_t expectedFifo[4] = {2, 4, 8, 16};
    for (unsigned i = 0; i < 4; ++i) {
        assert(cmd.ac[i].cw_min == expectedMin[i]);
        assert(cmd.ac[i].cw_max == expectedMax[i]);
        assert(cmd.ac[i].aifsn == expectedAifsn[i]);
        assert(cmd.ac[i].fifos_mask == expectedFifo[i]);
        assert(cmd.ac[i].edca_txop == 0);
    }
    assert(!d.stopAWDLRadio());
    return 0;
}
"""
        self.compile_run(p91._build_radio_harness(extra_radio))

    def test_v2510_3_idle_txba_retire_protected_during_active_rxba(self):
        extra_ba = r"""
int main() {
    ItlIwx d;
    auto r = txPeer(d, true);
    prepareTX(d, r);
    agreeTX(d);
    auto &tx = d.awdlRadio.blockAckTX;
    auto &rxSession = d.awdlBA.peers[0].sessions[0];
    assert(rxSession.firmware);

    // Advance 12 seconds past IdleRetireUS while RXBA continues receiving AirDrop frames.
    nowUS += TXBlockAckQueue::IdleRetireUS + 2000000ULL;
    d.awdlPeers.peers[0].lastSeenUS = nowUS;
    d.awdlPeers.peers[0].htCapabilitiesReceivedUS = nowUS;
    rxSession.lastDataUS = nowUS - 100000;
    d.awdlRadio.lastHeavyRXPayloadUS = nowUS - 100000;

    d.serviceAWDLTXBlockAck();
    assert(tx.phase == TXBlockAckQueue::Agreed && !tx.releasePeer);

    // Once RXBA has also gone idle for >= IdleRetireUS, idle retirement proceeds normally.
    nowUS += TXBlockAckQueue::IdleRetireUS + 2000000ULL;
    d.awdlPeers.peers[0].lastSeenUS = nowUS;
    d.awdlPeers.peers[0].htCapabilitiesReceivedUS = nowUS;
    d.serviceAWDLTXBlockAck();
    assert(tx.phase == TXBlockAckQueue::Retiring && tx.releasePeer);

    assert(!d.clearAWDLBlockAck());
    return 0;
}
"""
        self.compile_run(p91._build_ba_harness(extra_ba))


if __name__ == "__main__":
    unittest.main()
