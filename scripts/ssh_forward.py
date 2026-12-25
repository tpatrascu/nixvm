#!/usr/bin/env python3
"""Forward host IPv4 TCP connections to the current libvirt guest SSH address."""

import asyncio
import json
import os
from pathlib import Path
import socket
import sys

from ubuntu_vm import guest_ip


async def copy_stream(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def handle_client(reader, writer, connection):
    upstream = None
    try:
        address = await asyncio.to_thread(guest_ip, connection)
        remote_reader, upstream = await asyncio.wait_for(
            asyncio.open_connection(address, 22), timeout=10
        )
        await asyncio.gather(copy_stream(reader, upstream), copy_stream(remote_reader, writer))
    except (OSError, RuntimeError, TimeoutError) as error:
        print(f"SSH forwarding connection failed: {error}", file=sys.stderr, flush=True)
    finally:
        writer.close()
        if upstream:
            upstream.close()


def notify_ready():
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        if address.startswith("@"):
            address = "\0" + address[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(address)
            sock.sendall(b"READY=1")


async def serve(config):
    async def client(reader, writer):
        await handle_client(reader, writer, config["connection"])

    server = await asyncio.start_server(client, "0.0.0.0", config["port"], family=socket.AF_INET)
    notify_ready()
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve(json.loads(Path(sys.argv[1]).read_text())))
