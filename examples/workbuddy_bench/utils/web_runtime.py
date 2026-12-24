"""Generate a build overlay for the pinned Web release without changing tasks."""
import argparse
import hashlib
import json
from pathlib import Path

import yaml

SOURCE_SHA256 = '20fd48e9eb9633d43e16e0d22cbc18c866e31fe5ac55d68d2d99d908b4619f98'


def generate(release, output):
    files = sorted(Path(release).glob('tasks/*/environment/Dockerfile'))
    if len(files) != 70 or any(hashlib.sha256(p.read_bytes()).hexdigest() != SOURCE_SHA256 for p in files):
        raise ValueError('expected the 70 unchanged Web v1.0 Dockerfiles')
    source = files[0].read_text()
    # The current Playwright driver needs libatomic before it can install its
    # browser dependencies. HTTPS also avoids HTTP proxy cache inconsistencies.
    edited = source.replace('    xz-utils ', '    libatomic1 ' + chr(92) + '\n    xz-utils ', 1)
    edited = edited.replace('RUN apt-get update',
                            'RUN sed -i s,http://deb.debian.org,https://deb.debian.org,g '
                            '/etc/apt/sources.list.d/debian.sources '
                            '&& apt-get -o Acquire::Retries=3 update', 1)
    edited = '# Modified for Hermit: add libatomic1 and use Debian HTTPS with retries.\n' + edited
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    dockerfile = output / 'Dockerfile'
    dockerfile.write_text(edited)
    overlay = output / 'compose.yaml'
    overlay.write_text(yaml.safe_dump({'services': {'main': {'build': {'dockerfile': str(dockerfile)}}}}))
    (output / 'manifest.json').write_text(json.dumps({
        'source_sha256': SOURCE_SHA256,
        'runtime_sha256': hashlib.sha256(edited.encode()).hexdigest(),
        'task_count': 70,
        'changes': ['libatomic1', 'Debian HTTPS', 'apt download retries'],
    }, indent=2) + '\n')
    return overlay


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(generate(args.release, args.output))
