"""End-to-end checks against an unsaved Blender scene."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


async def summary(server, stage):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    stage('stdio')
    params = StdioServerParameters(command=sys.executable, args=[str(server)],
                                   env={**os.environ, 'BLENDER_MCP_HOST': '127.0.0.1'})
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        name = 'blender_get_objects_summary'
        if name not in {t.name for t in (await client.list_tools()).tools}:
            raise RuntimeError(name)
        snapshots = []
        for _ in range(2):
            response = await client.call_tool(name, {})
            data = json.loads(response.content[0].text)
            if response.isError or data.get('status') != 'ok':
                print(data.get('message', 'MCP error')[:250])
                raise RuntimeError(name)
            result = data['result']
            stage('scene')
            if result['object_count'] != len(result['objects']):
                raise ValueError('Incomplete inventory')
            snapshots.append(result)
        if snapshots[0] != snapshots[1]:
            raise ValueError('Scene changed')
        print('Verified object count:', snapshots[0]['object_count'])


def blender(exe, server, stage):
    stage('addon')
    base = [str(exe), '--background', '--online-mode', '--disable-autoexec', '--threads', '1']
    subprocess.run(base + ['--python-exit-code', '4', '--python', str(Path(__file__).with_name('enable.py'))],
                   check=True, timeout=90)
    stage('connect')
    endpoint = ('127.0.0.1', 9876)
    with socket.socket() as probe:
        probe.bind(endpoint)
    proc = subprocess.Popen(base + ['--command', 'blender_mcp', '--host', endpoint[0]])
    try:
        for _ in range(120):
            if proc.poll() is not None:
                raise RuntimeError('Lab CLI stopped')
            with socket.socket() as probe:
                probe.settimeout(0.25)
                if probe.connect_ex(endpoint) == 0:
                    break
            time.sleep(0.25)
        else:
            raise TimeoutError('Lab CLI unavailable')
        asyncio.run(asyncio.wait_for(summary(server, stage), timeout=75))
        if proc.poll() is not None:
            raise RuntimeError('Lab CLI stopped')
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)
