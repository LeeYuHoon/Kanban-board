"""Explicit instruction adapter for reviewed Claude documentation plugins.

Hooks, scripts, agents, and implicit MCP connections are not part of this format.
MCP servers use their separately permissioned runtime adapter.
"""
import json
from pathlib import PurePosixPath


def body(root, document):
    if document['hosts'] != ['claude'] or document['entrypoint']:
        raise ValueError('Documentation plugins require Claude and no executable entrypoint.')
    if set(document['permissions']) - {'project.read'}:
        raise ValueError('Documentation plugins cannot request execution or write permissions.')
    manifest_path = '.claude-plugin/plugin.json'
    if manifest_path not in document['files']:
        raise ValueError('A plugin requires .claude-plugin/plugin.json.')
    manifest = json.loads((root / manifest_path).read_text())
    if not isinstance(manifest, dict) or set(manifest) - {'name','version','description','author','homepage','repository','license','keywords'}:
        raise ValueError('Plugin executable components or custom discovery paths are unsupported.')
    if manifest.get('name') != document['name'] or manifest.get('version') != document['version']:
        raise ValueError('Plugin name/version must match its pinned registration.')
    sections=[]
    for name in sorted(document['files']):
        path=PurePosixPath(name)
        skill=len(path.parts)==3 and path.parts[0]=='skills' and path.name=='SKILL.md'
        command=len(path.parts)==2 and path.parts[0]=='commands' and path.suffix=='.md'
        if skill or command:
            text=(root/name).read_text()
            if '\x00' in text:raise ValueError('Plugin instructions must be text.')
            sections.append('### '+name+'\n'+text)
        elif name!=manifest_path and name not in ('README.md','LICENSE','LICENSE.md','LICENSE.txt'):
            raise ValueError('Only documentation plugin skills and commands may be installed.')
    result='\n\n'.join(sections)
    if not result or len(result.encode())>256*1024:
        raise ValueError('A documentation plugin needs 1–256KiB of instructions.')
    return result
