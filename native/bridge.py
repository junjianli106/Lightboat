#!/usr/bin/python3 -I
"""Lightboat native messaging host for macOS. Only handles this Chrome extension."""
import concurrent.futures
import contextlib
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

ORIGIN = "chrome-extension://dahekcjcaklkoiodgbmlfkdakfnlagig/"
VERGE = (Path.home() / "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/clash-verge.yaml")
CORE = Path("/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo")
TEST_URL = "https://www.gstatic.com/generate_204"
SITE_GROUP = "LightboatAcademic"
ENV = {"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "HOME": str(Path.home())}
ALLOWED = {"ss", "ssr", "vless", "vmess", "trojan", "hysteria", "hysteria2", "tuic", "anytls", "socks5", "http", "snell"}
META = re.compile(r"剩余流量|到期时间|套餐到期|重置时间|距离下次|官网地址|订阅到期|流量重置|有效期至|ExpireDate|Traffic Left", re.I)
LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
MAX_COUNT = 1000


class Problem(Exception):
    """Only fixed, public error messages may leave this process."""


def read_nodes(file=None):
    # Extract only the inline proxies block of Verge's already-rendered YAML.
    # No reading profiles.yaml, fetching providers, executing scripts or copying other settings.
    path = file or VERGE
    if not path.is_file():
        raise Problem("请在 Clash Verge 中启用一个包含节点的配置")
    block = []
    with path.open("r", encoding="utf-8-sig") as f:
        size = 0
        for line in f:
            size += len(line)
            if size > 16 * 1024 * 1024:
                raise Problem("本地配置过大")
            if not block:
                if re.match(r"^proxies\s*:", line):
                    block.append(line)
            elif line.strip() and not line.startswith((" ", "-", "#", "\t")):
                break
            else:
                block.append(line)
    if not block:
        raise Problem("配置中没有内联节点。请在 Clash Verge 中选择带 proxies 的配置")
    ruby = ("STDIN.set_encoding('UTF-8'); "
            "v=Psych.safe_load(STDIN.read, aliases: false); "
            "STDOUT.write(JSON.generate(v.fetch('proxies')))")
    try:
        proc = subprocess.run(["/usr/bin/ruby", "--disable-gems", "-rpsych", "-rjson", "-e", ruby],
                              input="".join(block).encode(), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=7, env=ENV, check=True)
        items = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Problem("无法解析本地节点。请检查 Clash Verge 当前配置与系统 Ruby")
    if not isinstance(items, list) or len(items) > MAX_COUNT:
        raise Problem("需要 1 到 1000 个内联代理节点")
    nodes = {}
    for raw in items:
        if not isinstance(raw, dict) or raw.get("type") not in ALLOWED:
            continue
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip() or META.search(name) or not raw.get("server"):
            continue
        if any(k in raw for k in ("dialer-proxy", "interface-name", "routing-mark", "private-key-path", "certificate", "private-key")):
            continue
        ident = hashlib.sha256(name.encode()).hexdigest()[:24]
        # Display labels are untrusted. Do not show URL-like names, tokens or control characters.
        label = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", name).strip()
        if re.search(r"://|[?&](?:token|key)=|[a-zA-Z0-9_-]{25,}|@|/api/|[a-fA-F0-9]{20,}", label, re.I):
            label = "节点 " + ident[:6]
        nodes[ident] = ({"id": ident, "name": label[:100], "type": raw["type"]}, dict(raw, name="n"+ident))
    if not nodes:
        raise Problem("没有可用的内联节点。请检查 Clash Verge 的订阅")
    return nodes


def routing(settings, target):
    mode = settings.get("mode")
    if mode == "global":
        return ["MATCH,"+target]
    if mode != "rules" or settings.get("fallback") not in ("proxy", "direct"):
        raise Problem("请选择分流模式")
    actions = {"proxy": target, "direct": "DIRECT", "block": "REJECT"}
    rules = settings.get("rules")
    if not isinstance(rules, list) or len(rules) > 300:
        raise Problem("最多支持 300 条域名规则")
    lines = []
    for entry in rules:
        host = entry.get("host", "")
        if not host or len(host) > 253 or not all(LABEL.fullmatch(x) for x in host.split(".")) or entry.get("action") not in actions:
            raise Problem("域名规则无效")
        action = actions[entry["action"]]
        if re.fullmatch(r"[0-9.]+", host):
            try:
                ip = ipaddress.IPv4Address(host)
            except ValueError:
                raise Problem("IPv4 地址无效")
            lines.append(f"IP-CIDR,{ip}/32,{action},no-resolve")
        else:
            lines.append("DOMAIN-SUFFIX," + host + "," + action)
    lines.append("MATCH," + actions[settings["fallback"]])
    return lines


def site_config(msg, nodes):
    """Build the active core from local IDs only. Never accept a probe URL from Chrome."""
    main = nodes[msg["node"]][1]
    rules = routing(msg, main["name"])
    site = msg.get("academic")
    if msg["mode"] != "rules" or site is None:
        return [main], rules, []
    if not isinstance(site, dict):
        raise Problem("请检查学术网站设置")
    hosts = site.get("hosts")
    if not isinstance(hosts, list) or not 1 <= len(hosts) <= 20:
        raise Problem("请填写 1 到 20 个学术网站域名")
    for h in hosts:
        if (not isinstance(h, str) or len(h) > 253 or "." not in h
                or not all(LABEL.fullmatch(x) for x in h.split("."))
                or h.endswith((".local", ".localhost")) or h.split(".")[-1].isdigit()):
            raise Problem("学术网站只接受完整域名")
        if any(r["action"] != "proxy" and (h == r["host"] or h.endswith("." + r["host"]))
               for r in msg["rules"]):
            raise Problem("学术网站与直连或拦截规则冲突")
    primary, backup = site.get("primary"), site.get("backup")
    ids = [primary] if backup is None else [primary, backup]
    if not all(isinstance(i, str) and i in nodes for i in ids):
        raise Problem("学术节点已失效，请在分流设置中重新选择")
    if len(set(ids)) != len(ids):
        raise Problem("请选择不同的首选和备用节点")
    names = [nodes[i][1]["name"] for i in ids]
    proxies = [nodes[i][1] for i in dict.fromkeys([msg["node"]] + ids)]
    groups = []
    target = names[0]
    if len(names) == 2:
        target = SITE_GROUP
        groups.append({"name": target, "type": "fallback", "proxies": names,
                       "url": TEST_URL, "interval": 300, "timeout": 5000,
                       "lazy": True, "expected-status": "204"})
    specific = ["DOMAIN," + h + "," + target for h in dict.fromkeys(hosts)]
    return proxies, specific + rules, groups


class API(http.client.HTTPConnection):
    def __init__(self, filename, timeout):
        super().__init__("localhost", timeout=timeout)
        self.filename = filename

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.filename)


class Engine:
    """A private controller socket, an optional local HTTP port and a RAM-fed config."""
    def __init__(self, proxies, rules, listening, groups=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="lightboat-", dir="/tmp")
        self.sock = self.tmp.name + "/api.sock"
        self.port = 0
        self.process = None
        if listening:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                self.port = s.getsockname()[1]
        config = {"mode":"rule", "log-level":"silent", "allow-lan":False,
                  "bind-address":"127.0.0.1", "ipv6":True, "port":self.port,
                  "external-controller-unix":self.sock, "geo-auto-update":False,
                  "profile":{"store-selected":False,"store-fake-ip":False},
                  "dns":{"enable":False}, "tun":{"enable":False},
                  "proxies":proxies, "rules":rules}
        if groups:
            config["proxy-groups"] = groups
        try:
            self.process = subprocess.Popen([str(CORE), "-d", self.tmp.name, "-f", "/dev/stdin"],
                cwd=self.tmp.name, env=ENV, stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
            with self.process.stdin as out:
                out.write(json.dumps(config, ensure_ascii=False).encode())
            for _ in range(100):
                if self.process.poll() is not None:
                    break
                try:
                    if self.api("/version", .3).get("version"):
                        if self.port:
                            with socket.create_connection(("127.0.0.1",self.port),.3):
                                pass
                        return
                except (OSError, http.client.HTTPException, ValueError):
                    pass
                time.sleep(.035)
            raise Problem("独立内核启动失败。请刷新节点或检查 Clash Verge 版本")
        except BaseException:
            self.close()
            raise

    def api(self, path, timeout=6):
        with contextlib.closing(API(self.sock,timeout)) as api:
            api.request("GET", path, headers={"Connection":"close"})
            res = api.getresponse()
            if res.status != 200:
                return {}
            return json.loads(res.read(65536))

    def measure(self, ident):
        query = urllib.parse.urlencode({"url":TEST_URL,"timeout":4000})
        try:
            r = self.api("/proxies/n"+ident+"/delay?"+query)
            d = r.get("delay")
            return d if isinstance(d,int) and d > 0 else None
        except Exception:
            return None

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def close(self):
        if self.alive():
            self.process.terminate()
            try:
                self.process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.tmp.cleanup()


SIZES = (1, 4, 10)
DOWNLOAD_URL = "https://speed.cloudflare.com/__down"


def download_rate(port, mb, stop):
    # HTTPS through the isolated listener only. Never accept a URL from the UI.
    if type(mb) is not int or mb not in SIZES:
        raise Problem("请选择有效测试大小")
    size = mb * 1000000
    args = ["/usr/bin/curl", "-q", "--silent", "--fail", "--proto", "=https",
            "--noproxy", "", "--proxy", "http://127.0.0.1:%d" % port,
            "--connect-timeout", "6", "--max-time", "20", "--max-filesize", str(size),
            "--header", "Accept-Encoding: identity", "--header", "Cache-Control: no-cache",
            "--output", "/dev/null", "--write-out",
            "%{http_code} %{size_download} %{time_starttransfer} %{time_total}",
            DOWNLOAD_URL+"?bytes="+str(size)]
    with subprocess.Popen(args, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, close_fds=True) as proc:
        try:
            while proc.poll() is None:
                if stop.wait(.08):
                    return None
            if proc.returncode != 0:
                return None
            return parse_result(proc.stdout.read(200), size)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def parse_result(data, size):
    status, count, first, total = data.split()
    seconds = float(total)-float(first)
    if status!=b"200" or int(count)!=size or not (.001 < seconds <= 21):
        return None
    return round(size / seconds / 1000000, 3)


write_lock = threading.Lock()


def emit(value):
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    with write_lock:
        sys.stdout.buffer.write(struct.pack("=I",len(body))+body)
        sys.stdout.buffer.flush()


class Session:
    def __init__(self):
        self.nodes = {}
        self.active = self.staged = self.tester = None
        self.busy = False
        self.stop_test = threading.Event()
        self.lock = threading.RLock()
        self.closed = False
        self.task = None

    def downloads(self, chosen, mb):
        try:
            for index,(ident,raw) in enumerate(chosen):
                if self.stop_test.is_set():
                    break
                emit({"event":"downloading","node":ident,"index":index+1})
                rate = None
                try:
                    with contextlib.closing(Engine([raw], ["MATCH,"+raw["name"]], True)) as e:
                        if not self.stop_test.is_set():
                            rate = download_rate(e.port, mb, self.stop_test)
                except (OSError, ValueError, Problem, subprocess.SubprocessError):
                    pass
                if not self.stop_test.is_set():
                    emit({"event":"rate","node":ident,"rate":rate})
        finally:
            with self.lock:
                self.busy = False
                if not self.closed:
                    emit({"event":"finished","cancelled":self.stop_test.is_set()})

    def tests(self, chosen):
        test = None
        failed = False
        try:
            test = Engine([p for _,p in chosen], ["MATCH,REJECT"], False)
            with self.lock:
                if self.closed or self.stop_test.is_set():
                    return
                self.tester = test
            def measure(ident):
                if not self.stop_test.is_set():
                    ms = test.measure(ident)
                    if not self.stop_test.is_set():
                        emit({"event":"delay", "node":ident, "ms":ms})
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(measure, [i for i,_ in chosen]))
        except Exception:
            failed = True
        finally:
            with self.lock:
                if test:
                    test.close()
                self.tester = None
                self.busy = False
            if not self.closed:
                emit({"event":"finished", "failed":failed})

    def handle(self, msg):
        op = msg.get("op")
        if op == "list":
            if not CORE.is_file():
                raise Problem("没有找到 Clash Verge 内核，请将它安装在应用程序目录")
            self.nodes = read_nodes()
            return {"nodes":[info for info,_ in self.nodes.values()]}
        if op == "prepare":
            ident = msg.get("node")
            if ident not in self.nodes:
                raise Problem("节点已发生变化，请刷新列表")
            self.abort()
            proxies, rules, groups = site_config(msg, self.nodes)
            self.staged = Engine(proxies, rules, True, groups)
            return {"port": self.staged.port, "siteRouting": 1}
        if op == "commit":
            if not self.staged or not self.staged.alive() or self.staged.port != msg.get("port"):
                raise Problem("连接没有生效，已取消切换")
            old, self.active, self.staged = self.active, self.staged, None
            if old:
                old.close()
        elif op == "abort":
            self.abort()
        elif op == "disconnect":
            self.abort()
            if self.active:
                self.active.close()
                self.active = None
        elif op in ("measure","speed"):
            if self.busy:
                raise Problem("已有测速任务在运行")
            ids = msg.get("nodes")
            if not isinstance(ids,list) or not 0 < len(ids) <= MAX_COUNT or not all(i in self.nodes for i in ids):
                raise Problem("请选择有效节点")
            self.stop_test.clear()
            chosen = [(i,self.nodes[i][1]) for i in dict.fromkeys(ids)]
            if op == "speed":
                mb = msg.get("mb")
                if type(mb) is not int or mb not in SIZES:
                    raise Problem("每个节点可选 1、4 或 10 MB")
                self.task = threading.Thread(target=self.downloads,args=(chosen,mb),daemon=True)
            else:
                self.task = threading.Thread(target=self.tests,args=(chosen,),daemon=True)
            self.busy = True
            self.task.start()
        elif op == "cancel":
            self.stop_test.set()
        else:
            raise Problem("不支持此操作")
        return {}

    def watch(self):
        while not self.closed:
            time.sleep(1)
            with self.lock:
                if self.active and not self.active.alive():
                    old, self.active = self.active, None
                    old.close()
                    emit({"event":"lost","port":old.port})

    def abort(self):
        if self.staged:
            self.staged.close()
            self.staged = None

    def close(self):
        self.closed = True
        self.stop_test.set()
        with self.lock:
            self.handle({"op":"disconnect"})
            if self.tester:
                self.tester.close()
        if self.task and self.task.is_alive():
            self.task.join(timeout=5)


def main():
    os.umask(0o077)
    if sys.argv[1:] == ["--check"]:
        try:
            nodes=read_nodes()
            with contextlib.closing(Engine([item for info,item in nodes.values()], ["MATCH,REJECT"], False)) as eng:
                print("本地检测通过，找到 %d 个可选节点。内核 %s。" % (len(nodes), eng.api("/version")["version"]))
                print("未进行公网测速，未更改代理设置。")
            return 0
        except Exception as e:
            print(str(e) if isinstance(e,Problem) else "检测失败，请检查系统依赖与 Clash Verge 配置。")
            return 1
    if sys.argv[1:2] != [ORIGIN]:
        return 1
    def shutdown(*args):
        raise SystemExit
    signal.signal(signal.SIGTERM,shutdown)
    s = Session()
    threading.Thread(target=s.watch,daemon=True).start()
    try:
        while True:
            size = sys.stdin.buffer.read(4)
            if len(size)!=4:
                break
            n = struct.unpack("=I",size)[0]
            if not 0 < n <= 256*1024:
                break
            msg = json.loads(sys.stdin.buffer.read(n))
            if not isinstance(msg,dict) or not isinstance(msg.get("id"),int):
                break
            try:
                with s.lock:
                    payload = s.handle(msg)
                emit({"id":msg["id"],"ok":True,**payload})
            except Exception as e:
                emit({"id":msg["id"],"ok":False, "error":str(e) if isinstance(e,Problem) else "本地组件操作失败，请刷新后重试"})
    except (ValueError, BrokenPipeError, OSError):
        pass
    finally:
        s.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
