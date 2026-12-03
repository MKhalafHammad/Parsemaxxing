"""A fake Transport: no network. Endpoints map to (status, JSON-able body)."""

import base64
import json
import ssl

from parsemaxxing.environments.connectivity import Transport


def entry(content: dict, name: str = "x") -> dict:
    return {"name": name, "content": content}


def jwt(exp: int) -> str:
    def part(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

    return f"{part({'alg': 'HS512'})}.{part({'sub': 'parsemaxxing_read', 'exp': exp})}.c2ln"


class FakeTransport(Transport):
    def __init__(self, endpoints=None, addrs=("10.1.2.3",), tcp_error=None, tls_error=None):
        self.endpoints = endpoints or {}
        self.addrs, self.tcp_error, self.tls_error = list(addrs), tcp_error, tls_error
        self.calls: list[tuple] = []

    def resolve(self, host, port):
        return self.addrs

    def tcp(self, ip, port):
        self.calls.append(("tcp", ip, port))
        if self.tcp_error:
            raise self.tcp_error

    def tls(self, ip, port, host, ctx):
        self.calls.append(("tls", ip, host, ctx.verify_mode == ssl.CERT_REQUIRED))
        if self.tls_error:
            raise self.tls_error

    def get(self, ip, port, host, ctx, path, token):
        self.calls.append(("get", ip, host, path))
        endpoint = path.split("?")[0].removeprefix("/services/")
        status, body = self.endpoints.get(endpoint, (404, {"messages": ["not found"]}))
        if isinstance(body, Exception):
            raise body
        return status, json.dumps({"entry": body} if isinstance(body, list) else body).encode()
