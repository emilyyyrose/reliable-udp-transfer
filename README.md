# Reliable UDP Sender

A file-transfer sender that builds TCP-style reliability and congestion control on top of plain UDP. The sender splits a file into 1,000-byte segments and pushes them through a sliding window. It recovers from loss using cumulative ACKs, a single retransmission timer, and fast retransmit, and it sizes its window with slow start and congestion avoidance. All traffic passes through an impairment proxy that can drop, delay, jitter, reorder, and rate-limit packets in each direction. The receiver reassembles the file and confirms it arrived intact by comparing MD5 checksums.

## What I built vs. what was provided

This was a Network Fundamentals course project. **I implemented the sender's protocol decision logic** in `sender.java`:

- `sendStep` / `fillWindow`: filling the window up to `base + min(cwnd, maxWindow)`, and starting the timer when the flight goes from empty to non-empty
- `handleAck`: sorting each cumulative ACK as *advancing*, *duplicate* (`base - 1` while data is outstanding), or *stale*
- `handleAdvancingAck`: sliding `base`, resetting duplicate state, taking an RTT sample only for never-retransmitted segments (Karn's rule), and restarting or stopping the timer
- `handleDuplicateAck`: fast retransmit on exactly the third duplicate, once per `base`
- `handleTimeout`: Go-Back-N resend of every outstanding segment, exponential RTO backoff capped at 60 s, and window collapse
- `applyAckCredits`: window growth through slow start and additive increase
- `updateRtt`: Jacobson/Karels RTT estimation (α = 0.125, β = 0.25), with the RTO clamped to [100 ms, 60 s]

**Provided by the course scaffold:** the rest of `sender.java` (argument parsing, segmenting and Base64 framing, BEGIN/END control messages, the send-loop locking and sleep structure, the I/O-only `transmitFirst`/`retransmit` helpers, the ACK reader thread, and the log formats), plus all of `proxy.java` (network impairment) and `receiver.java` (in-order reassembly and MD5 verification).

## How it works

```
sender ──DATA──▶ proxy (loss · delay · jitter · reorder · bandwidth) ──▶ receiver
       ◀──ACK───                                                      ◀──
```

- **Wire format** (UTF-8 text over UDP):
  `BEGIN <id> <filename> <segments> <md5>` · `DATA <id> <seq> <base64>` · `ACK <id> <cumulative_seq>` · `END <id>`
- **Receiver**: accepts only the next in-order segment and discards anything ahead of it. Every ACK is cumulative: "I have everything through *n*."
- **Sender**: has two threads, the send loop (which polls every 5 ms) and an ACK reader. They share all protocol state under one lock.

## Build & run

Requires **Java 17+**. Each file runs directly from source:

```bash
mkdir -p out
head -c 200000 /dev/urandom > test.bin          # any file up to ~65 MB works

# terminal 1: receiver
java receiver.java 25000 out --verbose

# terminal 2: proxy, here dropping segment 10 once
java proxy.java --listen-port 25001 --receiver-host 127.0.0.1 --receiver-port 25000 \
  --delay-ms 20 --drop-data-once 10 --verbose

# terminal 3: sender
java sender.java 127.0.0.1 25001 test.bin --transfer-id demo
```

Other proxy impairments: `--data-loss`, `--ack-loss`, `--jitter-ms`, `--reorder-percent`, `--reorder-extra-ms`, `--bandwidth-kbps`, `--drop-ack-once`, and `--seed` (for repeatable runs).

## Sample output

200,000-byte random file (200 segments), proxy `--seed 7`, run locally:

| Scenario (proxy flags) | Retransmissions | Time | Received MD5 matches |
|---|---|---|---|
| Clean: `--delay-ms 20` | 0 | 0.57 s | ✓ |
| One scripted drop: `--delay-ms 20 --drop-data-once 10` | 11 | 0.79 s | ✓ |
| Lossy: `--delay-ms 20 --jitter-ms 10 --data-loss 5 --ack-loss 5 --reorder-percent 5 --reorder-extra-ms 15` | 317 | 76.7 s | ✓ |

Recovery from the scripted drop of segment 10 (sender trace, trimmed):

```
DUP_ACK ack=9 count=1
DUP_ACK ack=9 count=2
DUP_ACK ack=9 count=3
RESEND seq=10 reason=fast_retransmit
FAST_RETRANSMIT seq=10
...
ACK ack=10
RESEND seq=11 reason=timeout
...
TIMEOUT base=11 resending=10 rto_before=100.000 rto_after=200.000
ACK ack=11
```

```
RECEIVER_COMPLETE transfer=demo-scripted segments=200 bytes=200000 checksum=4e86cf4864fe7b506b43a014d4363a6d status=OK file=out/demo-scripted.received
```

## Known issues

- `timeouts` in the final `STATS` line is never incremented. The lossy run logged 83 `TIMEOUT` events but reported `timeouts=0`.
- `applyAckCredits` grows `cwnd` by one per ACKed segment until it reaches `maxWindow`, whether or not it is above `ssthresh`, so congestion avoidance never actually adds just one segment per window. In slow start, leftover credits can also push `cwnd` past `maxWindow` (the clean run ends with `final_cwnd=64`). Sending is still bounded correctly, because `fillWindow` uses `min(cwnd, maxWindow)`.
