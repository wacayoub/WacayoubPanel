# -*- coding: utf-8 -*-
"""Internet speed test run as its own process (no enigma2 imports).

python3 -I speedtest.py   measures ping, download and upload against speed.cloudflare.com
and writes its progress to /tmp/wacayoub-speed/status.json. Plain HTTP on purpose: TLS would
limit the result to what the receiver's processor can decrypt. Only random filler is sent.
"""
import json
import os
import random
import re
import socket
import struct
import subprocess
import sys
import threading
import time

try:
    from http.client import HTTPConnection
except ImportError:  # pragma: no cover
    from httplib import HTTPConnection

HOST = "speed.cloudflare.com"
STATUS = "/tmp/wacayoub-speed/status.json"
HISTORY = "/home/root/wacayoub-speed.json"
AGENT = {"User-Agent": "WacayoubPanel"}
DOWN_SECONDS, UP_SECONDS = 12.0, 10.0
# download servers, in order: the next one is used when one refuses (Cloudflare answers 429 after many tests)
DOWN_SOURCES = ((HOST, "/__down?bytes=10000000"), ("cachefly.cachefly.net", "/100mb.test"),
                ("speedtest.belwue.net", "/100M"))


def write_status(data, path=STATUS):
    try:
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path + ".tmp", "w") as fh:
            json.dump(data, fh)
        os.replace(path + ".tmp", path)
    except (IOError, OSError) as e:
        print("status: %s" % e)


def history(path=HISTORY):
    try:
        with open(path) as fh:
            return [r for r in json.load(fh) if isinstance(r, dict)]
    except (IOError, OSError, ValueError, TypeError):
        return []


def save_result(res, path=HISTORY):
    rows = [res] + history(path)
    try:
        with open(path + ".tmp", "w") as fh:
            json.dump(rows[:6], fh)
        os.replace(path + ".tmp", path)
    except (IOError, OSError) as e:
        print("history: %s" % e)


def mbps(nbytes, seconds):
    return nbytes * 8 / 1e6 / seconds if seconds > 0 else 0.0


def parse_ping(text):
    """Average ms from BusyBox / iputils ping output, None if no reply."""
    m = re.search(r"min/avg/max[^=]*=\s*[\d.]+/([\d.]+)/", text or "")
    return float(m.group(1)) if m else None


def ping(host):
    if not host:
        return None
    try:
        p = subprocess.Popen(["ping", "-c", "4", "-W", "2", host], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return parse_ping(p.communicate(timeout=20)[0].decode("utf-8", "replace"))
    except Exception:
        return None


def gateway():
    try:
        with open("/proc/net/route") as fh:
            for line in fh.readlines()[1:]:
                p = line.split()
                if len(p) > 2 and p[1] == "00000000":
                    g = int(p[2], 16)
                    return "%d.%d.%d.%d" % (g & 255, g >> 8 & 255, g >> 16 & 255, g >> 24 & 255)
    except (IOError, OSError, ValueError):
        pass
    return ""


def cpu_busy(seconds=1.0):
    """Busy % of all cores over 'seconds' (the load average is no guide: HiSilicon drivers keep it near 12)."""
    def sample():
        with open("/proc/stat") as fh:
            v = [int(x) for x in fh.readline().split()[1:]]
        return v[3] + v[4], sum(v)

    try:
        idle, total = sample()
        time.sleep(seconds)
        idle2, total2 = sample()
        return 100.0 * (1 - float(idle2 - idle) / (total2 - total))
    except (IOError, OSError, ValueError, IndexError, ZeroDivisionError):
        return 0.0


class Meter(object):
    def __init__(self):
        self.bytes = 0
        self.last = 0.0  # time of the latest counted bytes
        self.error = ""
        self.lock = threading.Lock()

    def add(self, n):
        with self.lock:
            self.bytes += n
            self.last = time.time()


def _download(meter, stop, sources=None):
    sources = list(sources or DOWN_SOURCES)
    while sources and time.time() < stop:
        host, path = sources[0]
        conn = HTTPConnection(host, timeout=8)
        try:
            conn.request("GET", path, headers=AGENT)
            resp = conn.getresponse()
            if resp.status != 200:
                meter.error = "serveur : HTTP %d" % resp.status
                sources.pop(0)
                continue
            while time.time() < stop:
                block = resp.read(16384)
                if not block:
                    break
                meter.add(len(block))
        except Exception as e:
            meter.error = str(e) or e.__class__.__name__
            time.sleep(0.5)
        finally:
            conn.close()


def _upload(meter, stop):
    """Counts a block only once the server answered, so buffered data is not counted as sent."""
    size = 65536
    while time.time() < stop:
        conn = HTTPConnection(HOST, timeout=15)
        try:
            began = time.time()
            conn.request("POST", "/__up", body=b"0" * size,
                         headers=dict(AGENT, **{"Content-Type": "application/octet-stream"}))
            resp = conn.getresponse()
            resp.read()
            if resp.status != 200:
                meter.error = "serveur : HTTP %d" % resp.status
                return
            meter.add(size)
            if time.time() - began < 1.5 and size < 4 * 1024 * 1024:
                size *= 2
        except Exception as e:
            meter.error = str(e) or e.__class__.__name__
            time.sleep(0.5)
        finally:
            conn.close()


def measure(worker, streams, seconds, report):
    """Mbit/s of 'streams' parallel workers; report(current_mbps, fraction) every half second."""
    meter = Meter()
    start = time.time()
    stop = start + seconds
    threads = [threading.Thread(target=worker, args=(meter, stop)) for _ in range(streams)]
    for t in threads:
        t.daemon = True
        t.start()
    while time.time() < stop and any(t.is_alive() for t in threads):
        time.sleep(0.5)
        now = time.time()
        report(mbps(meter.bytes, now - start), min(1.0, (now - start) / seconds))
    for t in threads:
        t.join(1.0)
    if not meter.bytes:
        raise IOError(meter.error or "aucune réponse du serveur")
    return mbps(meter.bytes, max(meter.last, start + 0.5) - start)


# ---------------------------------------------------------------- DNS
RESOLV = "/etc/resolv.conf"
DNS_CHOICES = [  # (key, name, servers)
    ("cloudflare", u"Cloudflare", ("1.1.1.1", "1.0.0.1")),
    ("google", u"Google", ("8.8.8.8", "8.8.4.4")),
    ("quad9", u"Quad9", ("9.9.9.9", "149.112.112.112")),
    ("opendns", u"OpenDNS", ("208.67.222.222", "208.67.220.220")),
    ("adguard", u"AdGuard", ("94.140.14.14", "94.140.15.15")),
]
DNS_NAMES = ("google.com", "youtube.com", "github.com", "facebook.com", "wikipedia.org", "speed.cloudflare.com")


def current_dns(path=RESOLV):
    try:
        with open(path) as fh:
            return [l.split()[1] for l in fh if l.startswith("nameserver") and len(l.split()) > 1]
    except (IOError, OSError):
        return []


def dns_name(servers, router=""):
    if not servers:
        return u"aucun"
    for _key, name, ips in DNS_CHOICES:
        if servers[0] in ips:
            return name
    return u"Box Internet" if servers[0] == router else servers[0]


def dns_query(name, ident):
    """An 'A record' question for name."""
    q = b"".join(struct.pack("B", len(p)) + p.encode("ascii") for p in name.split("."))
    return struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + q + b"\x00" + struct.pack(">HH", 1, 1)


def dns_time(server, name, timeout=1.5):
    """ms the server took to answer, None without an answer."""
    ident = random.randrange(1, 65535)
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    sk = socket.socket(family, socket.SOCK_DGRAM)
    try:
        sk.settimeout(timeout)
        began = time.time()
        sk.sendto(dns_query(name, ident), (server, 53))
        while True:
            data = sk.recv(512)
            if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == ident:
                return (time.time() - began) * 1000 if (struct.unpack(">H", data[2:4])[0] & 0x000F) == 0 else None
    except (socket.error, OSError):
        return None
    finally:
        sk.close()


def median(values):
    v = sorted(values)
    n = len(v)
    return None if not n else v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2.0


def compare_dns():
    """[{"name", "ip", "ms", "lost", "current"}], fastest first. Changes nothing."""
    router = gateway()
    used = current_dns()
    servers = [(name, ips[0]) for _k, name, ips in DNS_CHOICES]
    if router:
        servers.insert(0, (u"Box Internet", router))
    if used and used[0] not in [ip for _n, ip in servers] and dns_name(used, router) == used[0]:
        servers.insert(0, (used[0], used[0]))
    rows = []

    def one(name, ip):
        times = [dns_time(ip, n) for n in DNS_NAMES]
        good = [t for t in times if t is not None]
        ms = median(good)
        rows.append({"name": name, "ip": ip, "ms": None if ms is None else int(round(ms)), "lost": len(times) - len(good),
                     "current": bool(used) and dns_name(used, router) == name})

    threads = [threading.Thread(target=one, args=s) for s in servers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return sorted(rows, key=lambda r: (r["lost"] > 2, r["ms"] is None, r["ms"]))


def dns_script(key):
    """Shell body that sets one of DNS_CHOICES ('auto': back to the router's), the OpenATV way."""
    conf = "/etc/enigma2/nameserversdns.conf"
    if key == "auto":
        return ("echo '=== DNS automatique ==='\n"
                "if [ -f %(c)s.wp-backup ]; then mv -f %(c)s.wp-backup %(c)s; else rm -f %(c)s; fi\n"
                "killall -USR1 udhcpc 2>/dev/null\nsleep 3\n"
                "GW=$(ip route 2>/dev/null | awk '/^default/{print $3; exit}')\n"
                "if [ ! -f %(c)s ] && [ -n \"$GW\" ]; then { grep -v '^nameserver' /etc/resolv.conf; echo \"nameserver $GW\"; } > /tmp/resolv.wp; "
                "cat /tmp/resolv.wp > /etc/resolv.conf; rm -f /tmp/resolv.wp; fi\n") % {"c": conf} + _dns_check()
    name, ips = [(n, i) for k, n, i in DNS_CHOICES if k == key][0]
    return ("echo '=== DNS : %(n)s ==='\n"
            "[ -f %(c)s ] && [ ! -f %(c)s.wp-backup ] && cp %(c)s %(c)s.wp-backup\n"
            "printf 'nameserver %%s\\nnameserver %%s\\n' %(a)s %(b)s > %(c)s\n"
            "{ grep -v '^nameserver' /etc/resolv.conf; cat %(c)s; } > /tmp/resolv.wp && cat /tmp/resolv.wp > /etc/resolv.conf\n"
            "rm -f /tmp/resolv.wp\n") % {"n": name, "c": conf, "a": ips[0], "b": ips[1]} + _dns_check()


def _dns_check():
    return ("echo \"DNS actuels : $(awk '/^nameserver/{printf \"%s \", $2}' /etc/resolv.conf)\"\n"
            "if nslookup github.com >/dev/null 2>&1; then echo 'Test : OK'; "
            "else echo 'Test : ECHEC. Revenez en arriere avec « DNS automatique ».'; fi\n")


def verdict(down):
    if down >= 25:
        return u"Suffisant pour l'IPTV en 4K"
    if down >= 8:
        return u"Suffisant pour l'IPTV en Full HD (pas pour la 4K)"
    if down >= 4:
        return u"Suffisant pour l'IPTV en HD 720p seulement"
    if down >= 2:
        return u"Juste pour la SD : coupures probables en HD"
    return u"Trop lent pour l'IPTV : vérifiez le WiFi ou la connexion"


def run():
    res = {"state": "ping", "progress": 0.0, "busy": cpu_busy() > 60}
    write_status(res)
    res["router"] = ping(gateway())
    res["ping"] = ping("1.1.1.1")
    res["dns"] = dns_name(current_dns(), gateway())
    try:
        def down(value, frac):
            res.update(state="down", down=round(value, 2), progress=frac)
            write_status(res)

        def up(value, frac):
            res.update(state="up", up=round(value, 2), progress=frac)
            write_status(res)

        down(0.0, 0.0)
        res["down"] = round(measure(_download, 4, DOWN_SECONDS, down), 2)
    except Exception as e:
        res.update(state="error", text=u"Test impossible : %s  ·  réessayez dans quelques minutes" % e)
        write_status(res)
        return 1
    try:
        up(0.0, 0.0)
        res["up"] = round(measure(_upload, 2, UP_SECONDS, up), 2)
    except Exception as e:  # the download result stays valid
        res.update(up=None, up_error=u"%s" % e)
    res.update(state="done", progress=1.0, verdict=verdict(res["down"]), date=time.strftime("%d/%m %H:%M"))
    save_result(dict((k, res.get(k)) for k in ("date", "ping", "router", "down", "up", "dns")))
    write_status(res)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["dns"]:
        print(json.dumps(compare_dns()))
        raise SystemExit(0)
    raise SystemExit(run())
