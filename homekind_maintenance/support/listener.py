"""Unprivileged loopback ingress. Parent only accepts one opaque ticket per packet."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import socket
import sys


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


def exchange(channel, ticket):
    # SOCK_SEQPACKET preserves request boundaries. A failed exchange closes
    # the channel, so a late response cannot be delivered to a later client.
    try:
        if channel.send(ticket.encode("ascii")) != 64:
            raise OSError()
        response = channel.recv(1025)
        if not response or len(response) > 1024:
            raise ValueError()
        return json.loads(response)
    except Exception:
        channel.close()
        raise


class Handler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        self.close_connection = True
        data = json.dumps(body, separators=(",", ":")).encode()
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def send_error(self, code, *args):
        self.reply(code, {"error": "unavailable"})

    def do_POST(self):
        if self.path != "/v1/support":
            return self.send_error(404)
        try:
            if ("Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1
                    or self.headers.get_content_type() != "application/json"
                    or not 1 <= int(self.headers["Content-Length"]) <= 160):
                raise ValueError()
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])), object_pairs_hook=unique)
            if set(data) != {"ticket"} or not re.fullmatch(r"[a-f0-9]{64}", data["ticket"]):
                raise ValueError()
        except Exception:
            return self.send_error(400)
        try:
            result = exchange(self.server.channel, data["ticket"])
            if not isinstance(result, dict):
                raise ValueError()
        except Exception:
            return self.send_error(403)
        self.reply(200, result)


class Server(HTTPServer):
    def handle_error(self, *args):
        pass  # Never print request bodies or exception details.


def main(fd):
    if os.geteuid() != 65533 or os.getegid() != 65533 or os.getgroups():
        raise PermissionError()
    with socket.socket(fileno=fd) as channel, Server(("127.0.0.1", 8099), Handler) as server:
        channel.settimeout(24)
        server.channel = channel
        server.serve_forever()


if __name__ == "__main__":
    main(int(sys.argv[1]))
