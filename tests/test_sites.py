"""Offline tests. All destinations are .test, and all local proxies answer in memory."""
import contextlib
import http.client
from pathlib import Path
import socketserver
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"native"))
import bridge


class FakeSite(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(4)
        line=self.rfile.readline()
        if not line:
            return
        while self.rfile.readline().strip():
            pass
        if line.startswith(b"CONNECT"):
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            line=self.rfile.readline()
            while self.rfile.readline().strip():
                pass
        if b"generate_204" in line:
            self.server.probes += 1
            if self.server.down:
                return
            code,body="204 No Content",b""
        else:
            self.server.visits += 1
            if b"limit" in line:
                code="429 Too Many Requests"
            else:
                code="200 OK"
            body=self.server.node.encode()
        self.wfile.write(("HTTP/1.1 %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"%(code,len(body))).encode()+body)


class Sites(unittest.TestCase):
    def setUp(self):
        self.nodes={i:({},{"name":"n"+i,"type":"http","server":"127.0.0.1","port":12345})
                    for i in ("daily","first","second")}
        self.site={"hosts":["scholar.example.test","papers.example.test"],"primary":"first","backup":"second"}
        self.msg={"mode":"rules","fallback":"proxy","node":"daily","academic":self.site,
                  "rules":[{"host":"192.0.2.7","action":"direct"},{"host":"example.test","action":"proxy"}]}

    def test_default_and_fixed(self):
        for settings in [dict(self.msg,academic=None),dict(self.msg,mode="global")]:
            proxies,rules,groups=bridge.site_config(settings,self.nodes)
            self.assertEqual(len(proxies),1)
            self.assertEqual(groups,[])
            self.assertEqual(rules,bridge.routing(settings,"ndaily"))
        self.site.update(backup=None,primary="daily")
        proxies,rules,groups=bridge.site_config(self.msg,self.nodes)
        self.assertEqual((len(proxies),groups),(1,[]))
        self.assertEqual(rules[0],"DOMAIN,scholar.example.test,ndaily")
        self.assertIn("IP-CIDR,192.0.2.7/32,DIRECT,no-resolve",rules)

    def test_no_rule_injection_and_no_silent_overrides(self):
        for key,values in {"primary":[None,"unknown","second",["first"]],"backup":["bad","first"],
                           "hosts":[[],["bad,test"],["127.0.0.1"],["*.example.test"],["test"],["x.local"],
                                    ["https://scholar.example.test/"],["x.example.test"]*21]}.items():
            for value in values:
                msg=dict(self.msg,academic=dict(self.site,**{key:value}))
                with self.assertRaises(bridge.Problem): bridge.site_config(msg,self.nodes)
        for action in ("block","direct"):
            for host in ("example.test","scholar.example.test"):
                settings=dict(self.msg,rules=[{"host":host,"action":action}])
                with self.assertRaises(bridge.Problem): bridge.site_config(settings,self.nodes)
        _,_,groups=bridge.site_config(dict(self.msg,academic=dict(self.site,url="http://unused.test")),self.nodes)
        self.assertEqual(groups[0]["url"],"https://www.gstatic.com/generate_204")
        self.assertEqual(groups[0]["proxies"],["nfirst","nsecond"])

    def test_real_core_isolated(self):
        servers={}
        with contextlib.ExitStack() as stack:
            for name,(_,raw) in self.nodes.items():
                s=stack.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1",0),FakeSite))
                s.node=name
                s.down=False
                s.visits=s.probes=0
                threading.Thread(target=s.serve_forever,args=(.03,),daemon=True).start()
                stack.callback(s.shutdown)
                raw["port"]=s.server_address[1]
                servers[name]=s
            with patch.object(bridge,"TEST_URL","http://probe.example.test/generate_204"):
                proxies,rules,groups=bridge.site_config(self.msg,self.nodes)
            groups[0].update(interval=1,lazy=False)
            core=stack.enter_context(contextlib.closing(bridge.Engine(proxies,rules,True,groups)))
            def load(host,path="sample"):
                with contextlib.closing(http.client.HTTPConnection("127.0.0.1",core.port,timeout=4)) as c:
                    c.request("GET","http://"+host+"/"+path)
                    result=c.getresponse()
                    return result.status,result.read().decode()
            def wait_for(check):
                until=time.monotonic()+7
                while time.monotonic()<until:
                    if check():
                        return
                    time.sleep(.09)
                self.fail("Local fallback did not converge")
            def active():
                return core.api("/proxies/"+bridge.SITE_GROUP).get("now")
            wait_for(lambda:servers["first"].probes and servers["second"].probes)
            self.assertEqual(sum(s.visits for s in servers.values()),0)
            self.assertEqual(load("scholar.example.test"),(200,"first"))
            self.assertEqual(load("sub.scholar.example.test"),(200,"daily"))
            self.assertEqual(load("normal.example.test"),(200,"daily"))
            self.assertEqual(load("papers.example.test","limit"),(429,"first"))
            self.assertEqual(active(),"nfirst")
            self.assertEqual(servers["second"].visits,0)
            servers["first"].down=True
            wait_for(lambda:active()=="nsecond")
            self.assertEqual(load("scholar.example.test"),(200,"second"))
            self.assertEqual(load("normal.example.test"),(200,"daily"))
            servers["first"].down=False
            wait_for(lambda:active()=="nfirst")
            self.assertEqual(load("scholar.example.test"),(200,"first"))


if __name__=="__main__":
    unittest.main(verbosity=2)
