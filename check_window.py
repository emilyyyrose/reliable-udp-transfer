import re, sys
base = 0
max_outstanding = 0
sends = {}
for line in open(sys.argv[1]):
    m = re.match(r"SEND seq=(\d+)", line)
    if m:
        seq = int(m.group(1))
        sends[seq] = sends.get(seq, 0) + 1
        max_outstanding = max(max_outstanding, seq - base + 1)
        continue
    m = re.match(r"ACK ack=(\d+)", line)
    if m:
        base = int(m.group(1)) + 1

print("max segments ever outstanding:", max_outstanding)
dupes = {k: v for k, v in sends.items() if v > 1}
print("segments with more than one SEND:", dupes or "none")
