"""Authenticated encrypted queue relay. No source files or plaintext job content."""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import ssl
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from lumi_queue import MAX_ENVELOPE, Storage

MAX_REQUEST = MAX_ENVELOPE + 4096


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def token(value):
    if not isinstance(value,str) or len(value)<32 or not value.isascii() or any(c.isspace() for c in value):
        raise ValueError("Use a strong token, minimum 32 ASCII characters")
    return value


def is_loopback(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host=="localhost"


class Client:
    def __init__(self,url,credential):
        parts=urlsplit(url)
        if (parts.scheme not in {"http","https"} or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment or parts.path not in {"","/"}
                or (parts.scheme=="http" and not is_loopback(parts.hostname))):
            raise ValueError("Use a root HTTPS URL (HTTP only on loopback)")
        self.url=url.rstrip("/")
        self.credential=token(credential)
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())

    def call(self,action,**body):
        req=urllib.request.Request(self.url+"/"+action, data=json.dumps(body).encode(),
                                   headers={"Authorization":"Bearer "+self.credential,
                                            "Content-Type":"application/json"},method="POST")
        with self.opener.open(req,timeout=20) as response:
            raw=response.read(MAX_REQUEST+1)
        if len(raw)>MAX_REQUEST:
            raise ValueError("Response too large")
        return json.loads(raw)

    def submit(self,job_id,payload,max_attempts=3):
        return self.call("submit",id=job_id,payload=payload,max_attempts=max_attempts)["state"]

    def health(self):
        return self.call("health")

    def status(self,job_id):
        return self.call("status",id=job_id)["job"]

    def claim(self,lease_seconds=90):
        return self.call("claim",lease_seconds=lease_seconds)["job"]

    def renew(self,job_id,lease,lease_seconds=90):
        return self.call("renew",id=job_id,lease=lease,lease_seconds=lease_seconds)["ok"]

    def finish(self,job_id,lease,*,result=None,retry=False,failed=False):
        return self.call("finish",id=job_id,lease=lease,result=result,retry=retry,failed=failed)["ok"]


def server(store:Storage, host, port, client_token, worker_token, cert=None,key=None):
    tokens={"client":token(client_token),"worker":token(worker_token)}
    if hmac.compare_digest(tokens["client"],tokens["worker"]):
        raise ValueError("Client and worker tokens must differ")
    if bool(cert)!=bool(key) or (not cert and not is_loopback(host)):
        raise ValueError("Non-loopback binding requires TLS certificate and key")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass # No prompt, headers, addresses, or identifiers in logs.

        def respond(self,code,value):
            body=json.dumps(value,separators=(",",":")).encode()
            self.send_response(code)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.connection.settimeout(15)
            action=self.path[1:]
            role={"submit":"client","status":"client","health":"client","claim":"worker",
                  "renew":"worker","finish":"worker"}.get(action)
            expected="Bearer "+tokens.get(role,"invalid")
            given=self.headers.get("Authorization","")
            if role is None or not given.isascii() or not hmac.compare_digest(given,expected):
                self.respond(403,{"error":"forbidden"})
                return
            try:
                size=int(self.headers.get("Content-Length","-1"))
                if not 0<size<=MAX_REQUEST or self.headers.get("Transfer-Encoding"):
                    raise ValueError("bad size")
                args=json.loads(self.rfile.read(size))
                if not isinstance(args,dict):
                    raise ValueError("bad payload")
                if action=="submit":
                    result={"state":store.submit(args["id"],args["payload"],args.get("max_attempts",3))}
                elif action=="status":
                    result={"job":store.status(args["id"])}
                elif action=="health":
                    result=store.health()
                elif action=="claim":
                    result={"job":store.claim(args.get("lease_seconds",90))}
                elif action=="renew":
                    result={"ok":store.renew(args["id"],args["lease"],args.get("lease_seconds",90))}
                else:
                    result={"ok":store.finish(args["id"],args["lease"],result=args.get("result"),
                                              retry=args.get("retry",False),failed=args.get("failed",False))}
                self.respond(200,result)
            except (ValueError,TypeError,KeyError,UnicodeError):
                self.respond(400,{"error":"invalid request"})
            except (OSError,TimeoutError):
                self.close_connection=True

    httpd=ThreadingHTTPServer((host,port),Handler)
    if cert:
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version=ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert,key)
        httpd.socket=context.wrap_socket(httpd.socket,server_side=True)
    return httpd


def from_env(role):
    url=os.environ.get("LUMI_RELAY_URL")
    if not url:
        raise ValueError("LUMI_RELAY_URL is not configured")
    return Client(url,os.environ.get("LUMI_"+role.upper()+"_TOKEN",""))
