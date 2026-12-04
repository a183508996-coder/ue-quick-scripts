"""Package a built native bridge and the Python toolbox. No local project/assets included."""
import argparse
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--plugin',type=Path,required=True,help='UAT BuildPlugin package directory')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    plugin=args.plugin.resolve()
    if not (plugin/'UEQuickPivot.uplugin').is_file() or not (plugin/'Binaries/Win64/UnrealEditor-UEQuickPivot.dll').is_file():
        raise SystemExit('Expected a packaged UEQuickPivot Win64 editor plugin')
    # UAT can leave PDBs with local paths. Only ship the DLL and module manifest,
    # descriptor and our source, never test-project content, symbols or build intermediates.
    allowed={'.h','.cpp','.cs','.uplugin','.dll','.modules','.ini'}
    members=[(ROOT/'dist/UE材质工具箱.py','UE快捷工具箱.py'),
             (ROOT/'docs/使用说明.txt','使用说明.txt'),(ROOT/'docs/NATIVE_PIVOT.md','原生归轴与恢复.md')]
    for file in sorted(plugin.rglob('*')):
        relative=file.relative_to(plugin)
        if file.is_file() and relative.parts[0] in ('Binaries','Source','Config') and file.suffix in allowed:
            members.append((file,'Plugins/UEQuickPivot/'+relative.as_posix()))
    members.append((plugin/'UEQuickPivot.uplugin','Plugins/UEQuickPivot/UEQuickPivot.uplugin'))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(args.output,'w',zipfile.ZIP_DEFLATED) as archive:
        for file,name in members:archive.write(file,name)
    print(args.output)


if __name__=='__main__':main()
