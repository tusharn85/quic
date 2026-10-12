# QUIC / HTTP/3 toolbox

A ready-to-run container image with **HTTP/3 (QUIC)** support compiled into both
`curl` and `nginx`, built against a modern OpenSSL — plus the Dockerfile, build
notes, benchmark scripts, and a minimal `aioquic` client/server used to put it
together.

The point of this repo is to save people the painful part: getting `curl` and
`nginx` **actually linked against a QUIC-capable TLS stack**, with 0-RTT working,
without fighting the dynamic linker or the archived `quictls` fork. Pull the
image and you have working HTTP/3 clients and servers in seconds.

> ⚠️ This is a development / testing / benchmarking image. It is **not**
> hardened or patched for production use. See [Caveats](#caveats).

---

## Image

```bash
docker pull ghcr.io/tusharn85/quic:v1
```

Registry: `ghcr.io/tusharn85/quic` · Tag: `v1` · Platform: `linux`

### What's inside

| Component | Version | Notes |
|-----------|---------|-------|
| Base image | `ubuntu:20.04` | Runtime layer: only runtime libs installed; compiled artifacts copied in. |
| OpenSSL (for curl) | built from branch `openssl-4.0.1` | Official OpenSSL repo, configured with `enable-quic` + `enable-tls1_3`. Despite the `/usr/local/quictls` prefix, this is **vanilla OpenSSL, not the archived quictls fork**. |
| OpenSSL (for nginx) | built from branch `openssl-3.5.7` | Gives nginx full QUIC **including 0-RTT / early data** (OpenSSL ≥ 3.5.1 required for that). |
| curl | 8.x (built from `master`) | `HTTP3` in the `Features:` line; uses ngtcp2 + nghttp3. |
| nghttp3 | latest `main` | HTTP/3 framing library. |
| ngtcp2 | latest `main` | QUIC transport, with the OpenSSL crypto backend (`ngtcp2_crypto_ossl`). |
| nginx | 1.27.5 | Full module set, built `--with-http_v3_module`. |

> **Confirm the exact versions on your pull** — curl, nghttp3, and ngtcp2 were
> built from unpinned default branches, so the precise versions depend on the
> build date. The two OpenSSL versions above (4.0.1 for curl, 3.5.7 for nginx)
> also differ by design. Verify with:
>
> ```bash
> docker run --rm ghcr.io/tusharn85/quic:v1 curl --version
> docker run --rm --entrypoint nginx ghcr.io/tusharn85/quic:v1 -V
> ```

---

## Quick start

### Run the HTTP/3 server

The container's default command starts nginx, which listens for HTTP/3 (QUIC)
on **port 1094** (both UDP and TCP are exposed):

```bash
docker run --rm \
  -p 1094:1094/udp -p 1094:1094/tcp \
  ghcr.io/tusharn85/quic:v1
```

Then hit it with the bundled HTTP/3 curl from another shell:

```bash
curl -v --http3 https://localhost:1094/ -k
```

### Use the HTTP/3 curl directly

Override the default command to run curl against any HTTP/3 endpoint:

```bash
docker run --rm -it ghcr.io/tusharn85/quic:v1 \
  curl --http3 -v https://cloudflare-quic.com/
```

Look for ALPN negotiating `h3` and `Using HTTP/3` in the verbose output.

---

## HTTP/3 + 0-RTT with nginx

The nginx binary is built with HTTP/3 and 0-RTT. The relevant bits of config —
useful if you're adapting the bundled `nginx.conf` or bringing your own.

In the `http` block:

```nginx
ssl_session_cache   shared:SSL:10m;
ssl_session_timeout 1d;
ssl_early_data      on;            # 0-RTT
```

In each `server` block:

```nginx
listen 1094 quic reuseport;
listen [::]:1094 quic reuseport;
add_header Alt-Svc 'h3=":1094"; ma=86400';
```

If any location handles non-idempotent requests (POST/PUT/DELETE), guard it
against 0-RTT replay:

```nginx
location / {
    if ($ssl_early_data = 1) { return 425; }
    # ...
}
```

Verify 0-RTT is actually accepted:

```bash
openssl s_client -connect <host>:1094 -quic -sess_out session.pem
openssl s_client -connect <host>:1094 -quic -sess_in session.pem -early_data /dev/null
# look for "Early data was accepted" in the second run
```

---

## What else is in the repo

| Path | What it is |
|------|------------|
| `Dockerfile` | Builds the runtime image: starts from `ubuntu:20.04`, installs runtime libraries, copies the pre-built QUIC artifacts (`stage/`), config, and scripts, and launches the server via `start.sh`. |
| `curl-quic installation.md` | Full, annotated build log for curl + HTTP/3 (OpenSSL → nghttp3 → ngtcp2 → curl), including the linker gotchas that trip most people up. |
| `nginx-quic installation.md` | Build notes for nginx + HTTP/3 + 0-RTT, why to avoid the archived `quictls` fork, and the config needed for early data. |
| `quic_bare/server.py`, `quic_bare/client.py` | A dependency-light HTTP/3 demo using [`aioquic`](https://github.com/aiortc/aioquic) — a server that answers on UDP 4433 and a matching client. Handy for a quick end-to-end QUIC test without curl/nginx. |
| `curlPull.sh` | Parallel HTTP/3 throughput benchmark: N concurrent `curl` workers pulling large files for a fixed duration, reporting GB/s and Gbps. |
| `symlinks.sh` | Helper that symlinks a single large test file into `traffic_*.bin` so you can drive many parallel transfers off one real file. |

### Running the aioquic demo

```bash
# generate a self-signed cert first (cert.pem / key.pem next to server.py)
python3 server.py                       # listens on udp://0.0.0.0:4433
python3 client.py <server_host> 4433 /   # prints the response body
```

---

## Building it yourself

The committed `Dockerfile` assembles the **runtime** image: it copies the
already-compiled QUIC artifacts from a `stage/` directory into a slim
`ubuntu:20.04` layer with only the runtime libraries. It does **not** compile
OpenSSL/curl/nginx itself — those come from the step-by-step builds in:

- [`curl-quic installation.md`](./curl-quic%20installation.md)
- [`nginx-quic installation.md`](./nginx-quic%20installation.md)

To make this fully reproducible from source, fold those build steps into a
**multi-stage** Dockerfile (full toolchain in the build stage; copy only
`/usr/local/quictls`, `/usr/local/bin/curl`, `/usr/local/lib/libcurl*` and the
`ld.so.conf.d` entries into the runtime stage) and pin every component version.

---

## Some words of caution

- OpenSSL and nginx - latest at build time
- Base image is `ubuntu:20.04` 
- curl/nghttp3/ngtcp2 come from default branches
- **Third-party licenses.** This image redistributes OpenSSL (Apache-2.0),
  curl (curl license), and nginx (2-clause BSD) binaries. Their license notices
  apply to the bundled components.
