# lanchat

**Chat with everyone on your network from one Python file.** Run `server.py` on one machine, share the address, and anyone on the same Wi-Fi or LAN opens it in a browser. No install, no accounts, no internet.

![lanchat showing three people chatting with a user list](docs/chat.png)

## Quick start

```bash
python3 server.py
```

```
  lanchat

  local    http://localhost:8000
  network  http://192.168.1.23:8000   <- share this

  Ctrl+C to stop
```

Everyone else opens the `network` address in a browser, picks a nickname and starts typing.

![The nickname prompt](docs/login.png)

- Python 3.8 or newer, standard library only
- The host runs `server.py`. Everyone else only needs a browser
- `index.html` holds all the HTML, CSS and JavaScript, and the server hands it out

## Commands

| Command | What it does |
| --- | --- |
| `/nick <name>` | Change your nickname |
| `/me <action>` | Say something in third person |
| `/users` | List who is online, with IP and time connected |
| `/clear` | Clear your own screen |
| `/help` | Show this list |

`↑` and `↓` walk through what you typed before. When the tab is in the background, the page title shows how many messages you missed.

## Options

```
python3 server.py --port 9000        # listen on another port
python3 server.py --host 127.0.0.1   # only accept this machine
```

If other devices can't connect, allow the port through the host's firewall.

## How it works

```
browser ──GET /────────────▶ index.html
browser ──GET /events──────▶ server-sent events, one open stream per user
browser ──POST /send───────▶ JSON {id, text}, server fans it out to every stream
```

Messages live in memory only. The server keeps the last 200 to show people who join late, and forgets everything when it stops. If a connection drops, the browser reconnects by itself and keeps its nickname.

## Limits

- 500 characters per message, 5 messages per 3 seconds per user, 50 people per room
- Nicknames are 2 to 16 letters, digits, `_` or `-`, and unique without regard to case

## Security

lanchat is built for networks you trust, like your home, a classroom or a lab.

- There are no passwords and the traffic is plain HTTP, so anyone on the network can join and read it
- The person running the server sees every message in the terminal
- Don't forward the port to the internet
- Messages are shown as text only, never as HTML, and the page is served with a strict Content Security Policy

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
