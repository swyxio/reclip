import re, time
from pathlib import Path

STRATEGIES = {'default','browser','mobile','referer','impersonate','cloudflare','origin','auto'}
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36'

def options(data):
    strategy = data.get('strategy', 'default')
    if strategy not in STRATEGIES: raise ValueError('Unknown strategy')
    return ['default','browser','mobile','referer','origin','cloudflare','impersonate'] if strategy == 'auto' else [strategy]

def flags(strategy, url, custom_headers):
    from urllib.parse import urlparse
    flags = []
    if strategy in ('browser','referer','origin','cloudflare'):
        flags += ['--user-agent', UA]
    if strategy == 'mobile':
        flags += ['--user-agent', 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1']
    if strategy in ('referer','origin','cloudflare'):
        parsed = urlparse(url)
        origin = f'{parsed.scheme}://{parsed.netloc.rsplit("@", 1)[-1]}'
        flags += ['--referer', origin + '/']
        if strategy == 'origin':
            flags += ['--add-headers', f'Origin:{origin}']
    if strategy in ('impersonate','cloudflare'): flags += ['--impersonate','chrome']
    if strategy == 'cloudflare': flags += ['--extractor-args','generic:impersonate=chrome']
    for line in str(custom_headers or '').splitlines():
        if not line.strip(): continue
        if ':' not in line: raise ValueError('Invalid header')
        name,value=line.split(':',1)
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+",name.strip()) or len(value)>4096: raise ValueError('Invalid header')
        flags += ['--add-headers',f'{name.strip()}:{value.strip()}']
    return flags

def video_selector(format_id):
    if not format_id:
        return 'bestvideo+bestaudio/best'
    # Keep the selected quality whether its audio is muxed or separate.
    return f'{format_id}[acodec!=?none]/{format_id}+bestaudio'


def execute(data, extra, timeout, workdir, run_command):
    attempts = []
    deadline = time.monotonic() + timeout
    for strategy in options(data):
        if attempts and workdir:
            # A failed profile can leave fragments or a partial for a different stream.
            for partial in Path(workdir).glob('video.*'):
                if partial.is_file() or partial.is_symlink():
                    partial.unlink()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('Downloader timed out')
        command = [
            'yt-dlp', '--ignore-config', '--no-playlist', '--playlist-items', '1',
            '--js-runtimes', 'node', '--no-progress', '--concurrent-fragments', '4',
            *flags(strategy, data['url'], data.get('headers')), *extra, '--', data['url'],
        ]
        result = run_command(command, remaining, workdir)
        if result.returncode == 0:
            return result, strategy
        errors = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        if any(re.search(r'\bHTTP Error 429\b', line, re.IGNORECASE) for line in errors):
            raise RuntimeError('The site rate-limited this request (HTTP 429). Try again later.')
        tail = errors[-1] if errors else 'yt-dlp failed'
        tail = tail.replace(data['url'], '[URL]')
        for line in str(data.get('headers') or '').splitlines():
            if ':' in line:
                value = line.split(':', 1)[1].strip()
                if value:
                    tail = tail.replace(value, '[redacted]')
        attempts.append(strategy + ': ' + tail[-500:])
    raise RuntimeError('All strategies failed. ' + ' | '.join(attempts))
