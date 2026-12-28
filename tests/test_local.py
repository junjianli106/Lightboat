"""Offline regression tests. All servers and configurations are synthetic."""
from pathlib import Path
import base64
import contextlib
import hashlib
import http.client
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"native"))
import bridge

YAML="""mixed-port: 7897
secret: synthetic-secret
proxies:
- {name: "剩余流量 10 GB", type: http, server: 127.0.0.1, port: 30000}
- {name: "测试 1", type: http, server: 127.0.0.1, port: 31234, password: sample-password}
- {name: "https://example.invalid/api/hidden", type: socks5, server: 127.0.0.1, port: 32345}
- {name: "套餐到期 2030", type: ss, server: 127.0.0.1, port: 32345}
proxy-providers:
  private:
    url: "https://example.invalid/private-feed"
rules:
- MATCH,DIRECT
"""

class Fixture(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(4)
        line=self.rfile.readline()
        if not line:
            return
        if line.startswith(b"CONNECT"):
            while self.rfile.readline().strip(): pass
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            line=self.rfile.readline()
        while self.rfile.readline().strip(): pass
        if b"generate_204" in line:
            self.wfile.write(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")
        else:
            self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\npass")


class Tests(unittest.TestCase):
    def setUp(self):
        self.d=tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.file=Path(self.d.name)/"clash-verge.yaml"
        self.file.write_text(YAML)

    def test_metadata(self):
        nodes=bridge.read_nodes(self.file)
        self.assertEqual(len(nodes),2)
        public=json.dumps([a for a,b in nodes.values()])
        for x in ("secret","password","127.0.0.1","31234","https:","hidden","private-feed"):
            self.assertNotIn(x,public)
        for info,raw in nodes.values():
            self.assertEqual(set(info),{"name","type","id"})
            self.assertEqual(raw["name"],"n"+info["id"])

    def test_invalid_yaml(self):
        for text in ["proxies: !!ruby/object:ERB {}", "proxy-providers: {}", "proxies: []"]:
            self.file.write_text(text)
            with self.assertRaises(bridge.Problem):
                bridge.read_nodes(self.file)

    def test_policy(self):
        make=lambda host:bridge.routing({"mode":"rules","fallback":"direct",
               "rules":[{"host":host,"action":"block"}]},"n1")
        self.assertEqual(make("ads.example.com"),["DOMAIN-SUFFIX,ads.example.com,REJECT","MATCH,DIRECT"])
        for bad in ("a,DIRECT","", "bad\nrule", "https://bad", "-bad", "127.0.0.1:123"):
            with self.assertRaises(bridge.Problem): make(bad)

    def test_ip_literal_routing(self):
        for action, target in (("direct","DIRECT"),("block","REJECT"),("proxy","n7")):
            prefs={"mode":"rules","fallback":"proxy","rules":[{"host":"192.0.2.7","action":action}]}
            self.assertEqual(bridge.routing(prefs,"n7"),[f"IP-CIDR,192.0.2.7/32,{target},no-resolve","MATCH,n7"])
            self.assertEqual(bridge.routing(dict(prefs,mode="global"),"n7"),["MATCH,n7"])
        for bad in ["192.0.2.555","192.0.2.0/24","127.1"]:
            with self.assertRaises(bridge.Problem):
                bridge.routing(dict(prefs,rules=[{"host":bad,"action":"direct"}]),"n7")

    def test_manifest_and_origin(self):
        m=json.loads((ROOT/"extension/manifest.json").read_text())
        self.assertIn("connect-src 'none'",m["content_security_policy"]["extension_pages"])
        self.assertEqual(set(m["permissions"]),{"storage","proxy","nativeMessaging"})
        for k in ("host_permissions","content_scripts","externally_connectable","update_url"):
            self.assertNotIn(k,m)
        h=hashlib.sha256(base64.b64decode(m["key"])).hexdigest()[:32]
        ext_id="".join(chr(97+int(k,16)) for k in h)
        self.assertEqual(bridge.ORIGIN,"chrome-extension://"+ext_id+"/")
        p=subprocess.run([sys.executable,"-I",str(ROOT/"native/bridge.py"),"other"],capture_output=True)
        self.assertNotEqual(p.returncode,0)
        self.assertFalse(p.stdout or p.stderr)

    def test_isolated_setup(self):
        home=Path(self.d.name)
        f=home/"Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/clash-verge.yaml"
        f.parent.mkdir(parents=True)
        f.write_text(YAML)
        env=dict(os.environ,HOME=str(home))
        cmd=[sys.executable,"-I",str(ROOT/"native/setup.py")]
        subprocess.run(cmd,env=env,check=True,capture_output=True)
        man=home/"Library/Application Support/Google/Chrome/NativeMessagingHosts/local.lightboat.bridge.json"
        reg=json.loads(man.read_text())
        self.assertEqual(reg["allowed_origins"],[bridge.ORIGIN])
        self.assertTrue(str(reg["path"]).startswith(str(home)+"/"))
        self.assertEqual(Path(reg["path"]).stat().st_mode & 0o777,0o700)
        subprocess.run(cmd+["--remove"],env=env,check=True,capture_output=True)
        self.assertFalse(man.exists() or Path(reg["path"]).exists())
        self.assertEqual(f.read_text(),YAML)

    def test_loopback_only(self):
        with socketserver.ThreadingTCPServer(("127.0.0.1",0),Fixture) as proxy:
            threading.Thread(target=proxy.serve_forever,daemon=True).start()
            ident="01234"
            entry={"name":"n"+ident,"type":"http","server":"127.0.0.1","port":proxy.server_address[1]}
            original=bridge.TEST_URL
            bridge.TEST_URL="http://latency.test/generate_204"
            try:
                with contextlib.closing(bridge.Engine([entry],["MATCH,n"+ident],True)) as engine:
                    wd=engine.tmp.name
                    self.assertEqual(Path(wd).stat().st_mode & 0o777,0o700)
                    self.assertFalse(any(p.suffix in (".yaml",".json") for p in Path(wd).iterdir()))
                    self.assertTrue(engine.measure(ident))
                    with contextlib.closing(http.client.HTTPConnection("127.0.0.1",engine.port,timeout=4)) as c:
                        c.request("GET","http://example.test/synthetic")
                        self.assertEqual(c.getresponse().read(),b"pass")
                self.assertFalse(Path(wd).exists())
            finally:
                bridge.TEST_URL=original
                proxy.shutdown()


    def test_rate_measurement(self):
        # The first byte arrives at 0.5s. One second of transfer yields 4 MB/s.
        self.assertEqual(bridge.parse_result(b'200 4000000 0.500 1.500',4000000),4.0)
        for response in (b'200 42 0.500 1.500',b'302 4000000 0.100 1.200',b'200 4000000 1.300 1.300'):
            self.assertIsNone(bridge.parse_result(response,4000000))

    def test_speed_bounds(self):
        s=bridge.Session()
        s.nodes={str(i):({}, {}) for i in range(6)}
        for ids,mb in [([],1),(['0'],True),(['0'],0),(['0'],50),(['0'],1.0),(['x'],1),(['0']*(bridge.MAX_COUNT+1),1)]:
            with self.assertRaises(bridge.Problem):
                s.handle({'op':'speed','nodes':ids,'mb':mb})
        self.assertFalse(s.busy)

    def test_all_nodes(self):
        from unittest.mock import patch
        s=bridge.Session()
        s.nodes={str(i):({}, {"name":"n"+str(i)}) for i in range(66)}
        with patch.object(bridge, "emit") as send, patch.object(bridge, "Engine"), patch.object(bridge, "download_rate",return_value=2.54) as probe:
            s.handle({"op":"speed","nodes":list(s.nodes)+["0"],"mb":1})
            s.task.join(6)
            self.assertFalse(s.busy)
            self.assertEqual(probe.call_count,66)
            rows=[call.args[0] for call in send.call_args_list if call.args[0]["event"]=="rate"]
            self.assertEqual([r["node"] for r in rows],list(s.nodes))
            self.assertEqual(send.call_args.args[0]["event"],"finished")

    def test_speed_request_safety(self):
        from unittest.mock import patch
        stopped=threading.Event()
        with patch.object(bridge.subprocess, "Popen") as launch:
            child=launch.return_value.__enter__.return_value
            child.poll.return_value=0
            child.returncode=0
            child.stdout.read.return_value=b'200 1000000 0.100 0.350'
            self.assertEqual(bridge.download_rate(12345,1,stopped),4.0)
            args=launch.call_args.args[0]
            self.assertEqual(args[-1],"https://speed.cloudflare.com/__down?bytes=1000000")
            self.assertEqual(args[args.index("--proxy")+1],"http://127.0.0.1:12345")
            self.assertEqual(args[args.index("--max-filesize")+1],"1000000")
            self.assertNotIn("--location",args)
            child.poll.return_value=None
            stopped.set()
            self.assertIsNone(bridge.download_rate(12345,1,stopped))
            child.kill.assert_called_once()

if __name__=="__main__":
    unittest.main(verbosity=2)
