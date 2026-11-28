"""Build the standalone UE script with the Python standard library."""
import argparse
import ast
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]


def src_file(relative):
    root=(ROOT/'src').resolve();path=(root/relative).resolve()
    if not path.is_relative_to(root):raise ValueError('Source path escapes src: '+relative)
    return path.read_text(encoding='utf-8')


def build_source():
    specs=json.loads(src_file('tools.json'));ids=set();engines={}
    if not isinstance(specs,list) or not specs:raise ValueError('tools.json must contain tools')
    for spec in specs:
        key=spec['id']
        if not re.fullmatch(r'[a-z][a-z0-9_-]*',key) or key in ids:raise ValueError('Invalid or duplicate tool id: '+key)
        ids.add(key)
        actions=spec['actions']
        if not actions or len(set(actions))!=len(actions) or any(not re.fullmatch(r'[a-z][a-z0-9_]*',a) for a in actions):raise ValueError('Invalid actions: '+key)
        code=src_file(spec['engine']);tree=ast.parse(code)
        if not any(isinstance(n,ast.ClassDef) and n.name==spec['entry_class'] for n in tree.body):raise ValueError('Missing entry class: '+key)
        html=src_file(spec['interface'])
        if "'/api/'" not in html:raise ValueError('UI must use the shared /api/ endpoint: '+key)
        html=html.replace("'/api/'",repr('/api/'+key+'/'))
        engines[key]=code+'\nINTERFACE = '+repr(html)+'\n'
    public=[{k:spec[k] for k in ('id','title','description')} for spec in specs]
    payload=json.dumps(public,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    html=src_file('ui/index.html')
    if html.count('__TOOL_SPECS__')!=1:raise ValueError('Missing tool registry placeholder')
    html=html.replace('__TOOL_SPECS__',payload)
    runtime=src_file('runtime.py')
    replacements={'ENGINE_SOURCES = {}':'ENGINE_SOURCES = '+repr(engines),'TOOL_SPECS = []':'TOOL_SPECS = '+repr(specs),'INTERFACE = ""':'INTERFACE = '+repr(html)}
    for old,new in replacements.items():
        if runtime.count(old)!=1:raise ValueError('Runtime placeholder missing: '+old)
        runtime=runtime.replace(old,new,1)
    ast.parse(runtime)
    return runtime


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check',action='store_true');args=parser.parse_args()
    source=build_source();output=ROOT/'dist/UE材质工具箱.py'
    if args.check:
        if not output.exists() or output.read_text(encoding='utf-8')!=source:raise SystemExit('dist is out of date; run python scripts/build.py')
        print('Build is reproducible and dist is current.')
    else:
        output.parent.mkdir(parents=True,exist_ok=True);output.write_text(source,encoding='utf-8');print(output)


if __name__=='__main__':main()
