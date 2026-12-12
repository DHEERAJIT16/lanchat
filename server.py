#!/usr/bin/env python3
"""lanchat: a one-file chat server for your local network.

Run it, share the printed URL, everyone on the same network opens it in a browser.
Standard library only. No accounts, no database, nothing leaves your network.
"""
import argparse
import json
import queue
import re
import socket
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

INDEX = Path(__file__).resolve().parent / "index.html"
NICK_RE = re.compile(r"[A-Za-z0-9_-]{2,16}")
ID_RE = re.compile(r"[A-Za-z0-9]{16,64}")
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
MAX_MSG = 500  # characters per message
MAX_BODY = 4096  # bytes per POST
MAX_CLIENTS = 50
HISTORY = 200  # messages replayed to new joiners
RATE_COUNT, RATE_SECS = 5, 3  # at most 5 messages per 3 seconds per client
PING_SECS = 15
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'")
HELP = [
    "/nick <name>   change your nickname",
    "/me <action>   say something in third person",
    "/users         list who is online",
    "/clear         clear your screen",
    "/help          show this list",
]


def log(text):
    print(f"{time.strftime('%H:%M:%S')}  {text}", flush=True)


class Client:
    def __init__(self, cid, nick, ip):
        self.id, self.nick, self.ip = cid, nick, ip
        self.born = time.time()
        self.q = queue.Queue(maxsize=256)
        self.stamps = deque(maxlen=RATE_COUNT)
        self.live = True

    def push(self, ev):
        try:
            self.q.put_nowait(ev)
        except queue.Full:
            pass  # shortcut: a client that stops reading loses events, it recovers on reconnect


class Room:
    def __init__(self):
        self.lock = threading.RLock()
        self.clients = {}
        self.history = deque(maxlen=HISTORY)

    def roster(self):
        with self.lock:
            return sorted(({"nick": c.nick, "ip": c.ip} for c in self.clients.values()),
                          key=lambda u: u["nick"].lower())

    def emit(self, ev, keep=True):
        ev["ts"] = int(time.time())
        with self.lock:
            if keep:
                self.history.append(ev)
            for c in list(self.clients.values()):
                c.push(ev)

    def emit_users(self):
        self.emit({"t": "users", "users": self.roster()}, keep=False)

    def taken(self, nick, me=None):
        return any(c.nick.lower() == nick.lower() for c in self.clients.values() if c is not me)

    def join(self, cid, nick, ip):
        """Returns (status, client, hello, is_new). A reconnect with a known id keeps its nick."""
        with self.lock:
            old = self.clients.get(cid)
            if old:
                nick = old.nick
            elif self.taken(nick):
                return 409, None, None, False
            elif len(self.clients) >= MAX_CLIENTS:
                return 503, None, None, False
            c = Client(cid, nick, ip)
            self.clients[cid] = c
            if old:
                old.live = False
                old.push(None)
            hello = {"t": "hello", "nick": nick, "ts": int(time.time()),
                     "history": list(self.history), "users": self.roster()}
        if not old:
            log(f"+ {nick} ({ip})")
        return 200, c, hello, old is None

    def announce_join(self, c):
        self.emit({"t": "sys", "text": f"{c.nick} joined"})
        self.emit_users()

    def leave(self, c):
        with self.lock:
            c.live = False
            if self.clients.get(c.id) is not c:
                return  # replaced by a newer connection from the same tab
            del self.clients[c.id]
        log(f"- {c.nick} ({c.ip})")
        self.emit({"t": "sys", "text": f"{c.nick} left"})
        self.emit_users()

    def tell(self, c, *lines):
        for line in lines:
            c.push({"t": "sys", "text": line, "ts": int(time.time())})

    def rename(self, c, new):
        with self.lock:
            if not NICK_RE.fullmatch(new):
                return self.tell(c, "nick must be 2-16 letters, digits, _ or -")
            if self.taken(new, me=c):
                return self.tell(c, f"{new} is already taken")
            old, c.nick = c.nick, new
        log(f"~ {old} is now {new}")
        self.emit({"t": "sys", "text": f"{old} is now known as {new}"})
        self.emit_users()
        c.push({"t": "you", "nick": new})

    def run(self, c, text):
        if text[0] != "/":
            log(f"{c.nick}: {text}")
            return self.emit({"t": "msg", "nick": c.nick, "text": text})
        cmd, _, arg = text[1:].partition(" ")
        arg = arg.strip()
        if cmd == "me" and arg:
            log(f"* {c.nick} {arg}")
            self.emit({"t": "me", "nick": c.nick, "text": arg})
        elif cmd == "nick":
            self.rename(c, arg)
        elif cmd == "users":
            now = time.time()
            self.tell(c, *(f"{o.nick:<16} {o.ip:<15} {int((now - o.born) // 60)}m"
                           for o in sorted(self.clients.values(), key=lambda o: o.nick.lower())))
        elif cmd == "help":
            self.tell(c, *HELP)
        else:
            self.tell(c, f"unknown command: /{cmd[:20]}  (try /help)")


class Handler(BaseHTTPRequestHandler):
    server_version = "lanchat"

    def log_message(self, *args):
        pass  # we print our own, shorter log

    def reply(self, status, body=b"", ctype="text/plain; charset=utf-8", extra=()):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            try:
                page = INDEX.read_bytes()
            except OSError:
                return self.reply(500, "index.html is missing next to server.py")
            self.reply(200, page, "text/html; charset=utf-8", [("Content-Security-Policy", CSP)])
        elif url.path == "/events":
            self.events(parse_qs(url.query))
        else:
            self.reply(404, "not found")

    def sse(self, ev):
        self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
        self.wfile.flush()

    def events(self, qs):
        room = self.server.room
        cid = qs.get("id", [""])[0]
        nick = qs.get("nick", [""])[0]
        if not (ID_RE.fullmatch(cid) and NICK_RE.fullmatch(nick)):
            return self.reply(400, "bad nick or id")
        status, c, hello, is_new = room.join(cid, nick, self.client_address[0])
        if status != 200:
            return self.reply(status, "nickname taken" if status == 409 else "room is full")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.sse(hello)
            if is_new:
                room.announce_join(c)
            while c.live:
                try:
                    ev = c.q.get(timeout=PING_SECS)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if ev is None:
                    break
                self.sse(ev)
        except OSError:
            pass  # client went away
        finally:
            room.leave(c)

    def do_POST(self):
        if self.path != "/send":
            return self.reply(404, "not found")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not 0 < n <= MAX_BODY:
            return self.reply(413, "bad body size")
        try:
            data = json.loads(self.rfile.read(n))
            cid, text = data["id"], data["text"]
        except (ValueError, KeyError, TypeError):
            return self.reply(400, "bad json")
        if not isinstance(cid, str) or not isinstance(text, str):
            return self.reply(400, "bad json")
        room = self.server.room
        c = room.clients.get(cid)
        if c is None:
            return self.reply(403, "not joined")
        text = CTRL_RE.sub(" ", text).strip()
        if not text or len(text) > MAX_MSG:
            return self.reply(400, "empty or too long")
        now = time.time()
        if len(c.stamps) == RATE_COUNT and now - c.stamps[0] < RATE_SECS:
            return self.reply(429, "slow down")
        c.stamps.append(now)
        room.run(c, text)
        self.reply(204)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False  # open event streams must not block shutdown

    def __init__(self, addr):
        self.room = Room()
        super().__init__(addr, Handler)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent, this only picks the outgoing interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser(description="Chat with anyone on the same network.")
    ap.add_argument("--host", default="0.0.0.0", help="address to bind (default: all interfaces)")
    ap.add_argument("--port", type=int, default=8000, help="port to listen on (default: 8000)")
    args = ap.parse_args()
    try:
        srv = Server((args.host, args.port))
    except OSError as e:
        raise SystemExit(f"lanchat: cannot listen on {args.host}:{args.port}: {e.strerror}")
    print(f"\n  lanchat\n\n  local    http://localhost:{args.port}\n"
          f"  network  http://{lan_ip()}:{args.port}   <- share this\n\n  Ctrl+C to stop\n", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
