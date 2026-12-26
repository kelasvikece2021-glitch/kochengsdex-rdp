"""Runs under the limited desktop account, never under the Actions agent."""
import importlib.metadata as packages
import json
import os
from pathlib import Path
import platform
import re
import shutil
import site
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import traceback

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import checks
import koch_blender as graphics

CLIENT = Path(r'C:\blender-mcp-client')
SERVER = CLIENT / 'blender_mcp_server.py'
LAB = graphics.ROOT / 'lab'
PYTHON = str(Path(sys.executable).resolve())
BASE = graphics.ROOT.parent / 'AI'
REPORT = Path(sys.argv[1])
state = {'versions': {}, 'stage': 'runtime', 'attempt': int(sys.argv[2])}
reason = 'runtime'


def step(code):
    global reason
    reason = code
    print(time.strftime('%FT%T'), state['stage'], code, flush=True)


def publish(**fields):
    state.update(fields)
    tmp = REPORT.with_suffix('.tmp')
    tmp.write_text(json.dumps(state), encoding='utf-8')
    tmp.replace(REPORT)


def run(*args, timeout=120, check=True, env=None):
    proc = subprocess.run([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding='utf-8', errors='replace', timeout=timeout, env=env)
    if check and proc.returncode:
        print('Exit code:', proc.returncode)
        for category, pattern in [('disk', 'no space left|disk full|not enough space'),
                                  ('network', 'could not resolve|name resolution|connection timed out|ENOTFOUND')]:
            if re.search(pattern, proc.stderr, re.I):
                step(category)
                break
        raise RuntimeError(Path(args[0]).name)
    return proc.stdout.strip() if proc.returncode == 0 else ''


def version(text):
    match = re.search(r'\d+\.\d+\.\d+(?:\.\d+)?\b', text.lstrip('v'))
    if not match:
        raise ValueError('No version')
    return match.group()


def pip_install(*requirements):
    step('install')
    run(PYTHON, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-cache-dir', '--user',
        '--index-url', 'https://pypi.org/simple', *requirements, timeout=720)
    site.addsitedir(site.getusersitepackages())


def installed(name):
    try:
        return packages.version(name)
    except packages.PackageNotFoundError:
        return ''


def repository(path, url, revision):
    step('source')
    # Public repositories must not use or prompt for the desktop user's
    # GitHub credentials. Clear every credential helper for these git
    # commands and disable interactive authentication.
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env['GCM_INTERACTIVE'] = 'never'
    env.pop('GIT_ASKPASS', None)
    env.pop('SSH_ASKPASS', None)

    def git(*args):
        return run('git', '-c', 'credential.helper=', '-c', 'core.askPass=',
                   '-c', 'safe.directory=' + path.as_posix(), '-c', 'core.autocrlf=false',
                   '-C', path, *args, env=env)
    if not (path / '.git').exists():
        path.mkdir(parents=True, exist_ok=True)
        if any(path.iterdir()):
            raise RuntimeError('Unmanaged checkout')
        with tempfile.TemporaryDirectory(dir=path) as work:
            checkout = Path(work) / 'source'
            run('git', '-c', 'credential.helper=', '-c', 'core.askPass=',
                '-c', 'core.autocrlf=false', 'clone', '--no-checkout', url, checkout,
                timeout=240, env=env)
            run('git', '-c', 'credential.helper=', '-c', 'core.askPass=',
                '-c', 'core.autocrlf=false', '-C', checkout, 'checkout', '--detach', revision,
                env=env)
            for item in checkout.iterdir():
                item.rename(path / item.name)
    if git('remote', 'get-url', 'origin') != url or git('status', '--porcelain'):
        raise RuntimeError('Not a clean managed checkout')
    if git('rev-parse', 'HEAD') != revision:
        git('fetch', '--no-tags', 'origin', revision)
        git('merge', '--ff-only', revision)
    if git('rev-parse', 'HEAD') != revision:
        raise RuntimeError('Revision mismatch')


def install_addon():
    repository(CLIENT, 'https://github.com/vinhelysia/blender-mcp.git', 'a23c7fc4ca0a62ee09f3ee1f0edc0cb11191ceb2')
    graphics.check_file(SERVER, '9da83732d91514bdb61a1ad0583f50ec6a3d1eaec58b74451f880d767daeb57d')
    repository(LAB, 'https://projects.blender.org/lab/blender_mcp.git', 'dbbf836ad4b1025f14a2b3b504c43903f39e0b04')
    src = LAB / 'addon/blender_mcp_addon'
    dest = Path(os.environ['APPDATA']) / 'Blender Foundation/Blender/5.3/extensions/user_default/mcp'
    step('addon')
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as work:
            shutil.copytree(src, Path(work) / 'mcp').rename(dest)
    step('conflict')
    for item in src.iterdir():
        if item.is_file():
            graphics.check_file(dest / item.name, graphics.digest(item))
    return tomllib.loads((dest / 'blender_manifest.toml').read_text())['version']


def user_environment():
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
        try:
            existing = winreg.QueryValueEx(key, 'BLENDER_BINARY')[0]
        except FileNotFoundError:
            existing = None
        if not existing:
            winreg.SetValueEx(key, 'BLENDER_BINARY', 0, winreg.REG_SZ, str(graphics.PORTABLE / 'blender.exe'))


def cli(*args, check=True):
    return run('cmd.exe', '/d', '/c', *args, check=check)


def configure():
    step('config')
    graphics.check_file(SERVER, '9da83732d91514bdb61a1ad0583f50ec6a3d1eaec58b74451f880d767daeb57d')
    manifest = (Path(os.environ['APPDATA']) / 'Blender Foundation/Blender/5.3/extensions/user_default/mcp'
                / 'blender_manifest.toml')
    if not manifest.is_file():
        raise RuntimeError('Addon missing')
    tomllib.loads(manifest.read_text(encoding='utf-8-sig'))
    mcp_version = installed('mcp')
    if not mcp_version.startswith('1.'):
        raise RuntimeError('MCP package missing')
    return mcp_version


def main():
    os.environ['PATH'] = (HERE / 'machine-path.txt').read_text(encoding='utf-8') + ';' + os.environ['PATH']
    user_environment()
    step('network')
    for host in ('github.com', 'pypi.org', 'projects.blender.org'):
        with socket.create_connection((host, 443), 12):
            pass
    step('disk')
    minimum = 4 if graphics.PORTABLE.exists() else 7
    if shutil.disk_usage(BASE).free < minimum * 1024**3:
        raise OSError('Disk')
    step('runtime')
    if Path(cli('python', '-c', 'import sys;print(sys.executable)')).resolve() != Path(PYTHON):
        raise RuntimeError('Python PATH mismatch')
    versions = state['versions']
    versions['runtime'] = platform.python_version()
    publish(stage='blender')
    step('install')
    graphics.ROOT.mkdir(parents=True, exist_ok=True)
    exe, mesa = graphics.provision(True)
    step('mesa')
    if not mesa:
        raise RuntimeError('Missing verified graphics libraries')
    step('version')
    versions['blender'] = version(graphics.check_blender(exe))
    publish(stage='bridge')
    addon_version = install_addon()
    if not installed('mcp').startswith('1.'):
        pip_install('mcp>=1.30.0,<2')
    checks.blender(exe, SERVER, step)
    versions['bridge'] = addon_version
    publish(stage='config')
    versions['config'] = configure()
    publish(done=True)


if __name__ == '__main__':
    BASE.mkdir(parents=True, exist_ok=True)
    os.chdir(BASE)
    os.environ['PYTHONUTF8'] = '1'
    with (BASE / 'installation.log').open('a', encoding='utf-8') as log:
        sys.stdout = sys.stderr = log
        try:
            main()
        except Exception as exc:
            traceback.print_tb(exc.__traceback__, file=log)
            print(type(exc).__name__)
            publish(error='timeout' if isinstance(exc, subprocess.TimeoutExpired) else reason)
            sys.exit(1)
