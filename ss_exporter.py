#!/usr/bin/env python3
"""Per-TCP-connection metrics from `ss -tin`, in Prometheus text format.

Run it while a transfer is happening:
  ss_exporter.py --sport 1094                          # print to stdout every second
  ss_exporter.py --sport 1094 --out /textfile/ss.prom  # node_exporter textfile collector
  ss_exporter.py --sport 1094 --listen 9105            # serve http://host:9105/metrics
  ss_exporter.py --sport 1094 --log bif.prom -i 0.1    # append timestamped samples

src = local end of the socket, dst = peer.
"""
import argparse
import ipaddress
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

PREFIX = "ss_tcp_"
LABELS = ("src", "dst", "src_port", "dst_port")


def field(key, scale=1.0, default=None):
    """Metric taken straight from one `key:value` field of ss."""
    def get(info):
        raw = info.get(key, default)
        return None if raw is None else float(str(raw).split("/")[0]) * scale
    return get


def in_mss(key):
    """ss reports this field in segments; convert to bytes."""
    return lambda info: float(info.get(key, 0)) * float(info["mss"]) if "mss" in info else None


# To add a metric: one line here. name: (help, type, function(info) -> value or None)
METRICS = {
    "bytes_in_flight":     ("Unacked segments x MSS, in bytes", "gauge", in_mss("unacked")),
    "cwnd_bytes":          ("Congestion window x MSS, in bytes", "gauge", in_mss("cwnd")),
    "mss_bytes":           ("Sender maximum segment size", "gauge", field("mss")),
    "rtt_seconds":         ("Smoothed round-trip time", "gauge", field("rtt", 1e-3)),
    "bytes_sent_total":    ("Bytes sent, including retransmits", "counter", field("bytes_sent", default=0)),
    "bytes_acked_total":   ("Bytes acknowledged by the peer", "counter", field("bytes_acked", default=0)),
    "bytes_retrans_total": ("Bytes retransmitted", "counter", field("bytes_retrans", default=0)),
}

ENDPOINTS = re.compile(r"(\S+):(\d+)\s+(\S+):(\d+)")
FIELDS = re.compile(r"(\w+):(\S+)")


def ip(text):
    addr = ipaddress.ip_address(text.strip("[]").split("%")[0])
    return getattr(addr, "ipv4_mapped", None) or addr


def parse(ss_output):
    """Yield (labels, info) for each socket in `ss -tinH` output."""
    conn = None
    for line in ss_output.splitlines():
        if line[:1].isspace():                      # indented line: TCP info of the socket above
            if conn:
                yield conn, dict(FIELDS.findall(line))
            conn = None
        else:
            m = ENDPOINTS.search(line)
            conn = (ip(m[1]), ip(m[3]), int(m[2]), int(m[4])) if m else None


def collect(args):
    out = subprocess.run(["ss", "-tinH", "state", "established"],
                         capture_output=True, text=True, check=True).stdout
    for (src, dst, sport, dport), info in parse(out):
        if args.src_net and src not in args.src_net:
            continue
        if args.dst_net and dst not in args.dst_net:
            continue
        if args.sport and sport != args.sport:
            continue
        if args.dport and dport != args.dport:
            continue
        yield (str(src), str(dst), sport, dport), info


def render(conns, timestamp_ms=None):
    """Prometheus text exposition. Timestamps are only added for the --log file."""
    stamp = f" {timestamp_ms}" if timestamp_ms else ""
    lines = []
    for name, (help_text, kind, value_of) in METRICS.items():
        samples = [(labels, value_of(info)) for labels, info in conns]
        samples = [(labels, v) for labels, v in samples if v is not None]
        if not samples:
            continue
        lines += [f"# HELP {PREFIX}{name} {help_text}", f"# TYPE {PREFIX}{name} {kind}"]
        for labels, v in samples:
            pairs = ",".join(f'{k}="{val}"' for k, val in zip(LABELS, labels))
            value = f"{v:.0f}" if v.is_integer() else f"{v:.9g}"   # keep byte counters exact
            lines.append(f"{PREFIX}{name}{{{pairs}}} {value}{stamp}")
    return "\n".join(lines) + "\n"


def serve(port, latest):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = latest["text"].encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    class Server(HTTPServer):
        address_family = __import__("socket").AF_INET6   # dual-stack on Linux

    threading.Thread(target=Server(("::", port), Handler).serve_forever, daemon=True).start()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--src-net", type=ipaddress.ip_network, help="local subnet, e.g. 2001:48d0:3001:111::/64")
    p.add_argument("--dst-net", type=ipaddress.ip_network, help="peer subnet")
    p.add_argument("--sport", type=int, help="local port")
    p.add_argument("--dport", type=int, help="peer port")
    p.add_argument("-i", "--interval", type=float, default=1.0, help="seconds between samples (default 1)")
    p.add_argument("--out", help="write the latest snapshot here (node_exporter textfile collector, *.prom)")
    p.add_argument("--log", help="append every sample here, with timestamps")
    p.add_argument("--listen", type=int, metavar="PORT", help="serve the latest snapshot on /metrics")
    p.add_argument("--once", action="store_true", help="take one sample and exit")
    args = p.parse_args()

    latest = {"text": ""}
    if args.listen:
        serve(args.listen, latest)

    while True:
        started = time.time()
        conns = list(collect(args))
        latest["text"] = render(conns)
        if args.out:                                 # atomic replace: a scrape never sees half a file
            tmp = f"{args.out}.{os.getpid()}.tmp"
            with open(tmp, "w") as f:
                f.write(latest["text"])
            os.replace(tmp, args.out)
        if args.log:
            with open(args.log, "a") as f:
                f.write(render(conns, int(started * 1000)))
        if not (args.out or args.log or args.listen):
            print(latest["text"], flush=True)
        if args.once:
            break
        time.sleep(max(0.0, args.interval - (time.time() - started)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
