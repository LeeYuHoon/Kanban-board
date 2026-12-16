"""Register the reviewed PM and research skills for both Claude Code and Codex.

Downloads unmodified SKILL.md files from pinned commits, verifies their SHA-256, registers each
as a documentation skill for the hosts claude and codex, enables it and records the metadata
and connection checks. No model is called and nothing is executed from the downloaded files.

  pm-*        anthropics/knowledge-work-plugins (Apache-2.0): spec, sprint planning, roadmap, status update
  research-*  phuryn/pm-skills (MIT): ideas, market sizing, competitors, assumptions, lean canvas

The representative-task check is intentionally not recorded here: it needs a real model run.
A task uses the pm-* skills through its 도구·규칙 tab with the trial option. The research-*
skills are the methods of the 아이디어·리서치 runs on the PM board.

Usage: python3 scripts/register_pm_skills.py [--db PATH] [--from DIRECTORY]
  --from  read from a local folder (<source>/<skill>.md and <source>/LICENSE) instead of downloading.
"""
import argparse
import hashlib
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kanban import capabilities, tool_registry
from kanban.store import Store

HOSTS = ('claude', 'codex')
# skills: name -> (path of its folder in the repository, SHA-256 of SKILL.md, capability)
SOURCES = {
    'pm': dict(
        repository='https://github.com/anthropics/knowledge-work-plugins', commit='02717ef04446b6ef5aa4b8af15bb536d79f42ed0',
        license='Apache-2.0', license_path='product-management/LICENSE',
        license_sha256='cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30', version_prefix='kwp-',
        skills={
            'write-spec': ('product-management/skills/write-spec', 'ca6670913878b4ac4582727562bfced5271492a5a800d934f68c9e7bc1cd4dcc', 'pm.spec'),
            'sprint-planning': ('product-management/skills/sprint-planning', 'c078d3f838c783e9ab53ca1a4b4c04dcd7930a55a995731b8c020cd656cb1edd', 'pm.sprint-planning'),
            'roadmap-update': ('product-management/skills/roadmap-update', 'bdb121e290b590d60b94bca84d1700a8803c78db9f68f2a28fd04ccfe8aceb9e', 'pm.roadmap'),
            'stakeholder-update': ('product-management/skills/stakeholder-update', 'bcdb8ee95dc34d025dcc3d98e7435c4dca45930581b3b7a8707f8770dd364e79', 'pm.status-update'),
        }),
    'research': dict(
        repository='https://github.com/phuryn/pm-skills', commit='9af7bfd0bc47fdad43c2eaa7a43cd13918e7aaef',
        license='MIT', license_path='LICENSE',
        license_sha256='a2c922f9b81b4f40347ddfa79c38eda0f1278b5a6d108bd4099b4da254c774ee', version_prefix='pms-',
        skills={
            'brainstorm-ideas-new': ('pm-product-discovery/skills/brainstorm-ideas-new', '400e5e0760d6dc52bfe34953d90db6223df532ce720d7e85568696ab5c3d34d2', 'research.ideas'),
            'market-sizing': ('pm-market-research/skills/market-sizing', '96d1250ba0ab7e5b64c9be8278f63f9661b510237e423b42ef70ab914184faf8', 'research.market-sizing'),
            'competitor-analysis': ('pm-market-research/skills/competitor-analysis', '8e627fc7fba96f223ad9f8fd23c6033a429cc28f9e9ce2d672854c6851810c2b', 'research.competitors'),
            'identify-assumptions-new': ('pm-product-discovery/skills/identify-assumptions-new', '962b1e0c01e45ceb930e4d806c0ffb05e36cf25dcfef5497e7828d89d6ae474b', 'research.assumptions'),
            'lean-canvas': ('pm-product-strategy/skills/lean-canvas', '5bafe7a33cf57631937fa863ebc6c3d3b0679808a6e5b5fa04b70be615fbc240', 'research.lean-canvas'),
        }),
}


def fetch(key, source, name, local):
    """One pinned file (a skill, or the LICENSE when name is None), from the local folder when given."""
    if local:
        return (Path(local) / key / ('LICENSE' if name is None else name + '.md')).read_bytes()
    path = source['license_path'] if name is None else source['skills'][name][0] + '/SKILL.md'
    url = source['repository'].replace('https://github.com/', 'https://raw.githubusercontent.com/') + '/' + source['commit'] + '/' + path
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'kanban-pm-skills'}), timeout=20) as response:
        return response.read(1024 * 1024)


def verified(key, source, name, expected, local):
    content = fetch(key, source, name, local)
    actual = hashlib.sha256(content).hexdigest()
    if actual != expected:
        raise SystemExit(key + '/' + (name or 'LICENSE') + ': 고정한 해시와 다릅니다 (' + actual + '). 등록하지 않았습니다.')
    return content


def register(store, local=None, versions=None):
    """Returns one row per skill and host: (name, host, release_id, stages or reason)."""
    versions = versions or {host: capabilities.host_version(host) for host in HOSTS}
    # Every file is checked before the first registration, so a mismatch registers nothing.
    files = {}
    for key, source in SOURCES.items():
        files[key, None] = verified(key, source, None, source['license_sha256'], local)
        for name, (_, digest, _) in source['skills'].items():
            files[key, name] = verified(key, source, name, digest, local)
    rows = []
    with tempfile.TemporaryDirectory(prefix='pm-skills-') as temp:
        for key, source in SOURCES.items():
            for name, (path, _, capability) in source['skills'].items():
                bundle = Path(temp) / key / name
                bundle.mkdir(parents=True)
                (bundle / 'SKILL.md').write_bytes(files[key, name])
                (bundle / 'LICENSE').write_bytes(files[key, None])
                (bundle / 'SOURCE.txt').write_text('Unmodified copy of ' + path + '/SKILL.md\n' + source['repository'] + ' at commit '
                                                   + source['commit'] + '\nLicense: ' + source['license'] + ' (see LICENSE)\n')
                release = tool_registry.register(store, dict(directory=str(bundle), metadata=dict(
                    name=key + '-' + name, version=source['version_prefix'] + source['commit'][:7], kind='skill',
                    source=source['repository'] + '/tree/' + source['commit'] + '/' + path, license=source['license'],
                    hosts=list(HOSTS), capabilities=[capability], permissions=['project.read'], dependencies=[], entrypoint=[])))
                tool_registry.install(store, release['id'], True)
                for host in HOSTS:
                    if not versions.get(host):
                        rows.append((release['name'], host, release['id'], '호스트 CLI 버전을 확인하지 못해 연결 확인을 건너뜀'))
                        continue
                    combo = dict(host=host, host_version=versions[host], model='default', device='main',
                                 auth='configured', permissions=['project.read'])
                    capabilities.probe(store, release['id'], combo)
                    status = capabilities.status(store, release['id'], combo)
                    rows.append((release['name'], host, release['id'], {stage: status[stage]['status'] for stage in ('metadata', 'connection', 'task')}))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--db', help='작업실 DB 경로 (기본: KANBAN_DB 또는 .local/kanban.sqlite3)')
    parser.add_argument('--from', dest='local', help='내려받는 대신 읽을 로컬 폴더')
    args = parser.parse_args()
    store = Store(args.db) if args.db else Store()
    for name, host, release_id, result in register(store, args.local):
        print(name, host, release_id[:12], result)
    print('DB:', store.path)


if __name__ == '__main__':
    main()
