"""Isolated network-library rebuild, one queue initialization fix only.

Does not run simulations, replace original objects/libraries, or set global
loader variables. The returned library needs explicit loader configuration.
"""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from revision_20261124.queue_fix import prepared_source,SOURCE
OLD=ROOT/'.tools/backend-source-rebuild-02'


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def link_command(line,obj,library):
    args=shlex.split(line)
    if args[:2]!=[':','&&'] or args[-2:]!=['&&',':']:
        raise ValueError('unexpected link wrapper')
    args=args[2:-2]
    target='src/network/CMakeFiles/libnetwork-obj.dir/utils/broadcom-egress-queue.cc.o'
    if args.count(target)!=1:raise ValueError('missing unique queue object')
    args[args.index(target)]=str(obj)
    args[args.index('-o')+1]=str(library)
    return args


def link_inputs(args,cwd,excluded):
    """Record file operands, not linker flags such as -Wl,-soname,*.so."""
    return {str(Path(a) if Path(a).is_absolute() else cwd/a):
            digest(Path(a) if Path(a).is_absolute() else cwd/a)
            for a in args if not a.startswith('-') and
            a.endswith(('.o','.so','.a')) and a not in excluded}


def restore_objects(args,cwd,entries,folder,excluded):
    """Compile cleaned object files into the isolated folder, never in OLD."""
    commands=[];sources={};result=list(args)
    indexed={}
    for entry in entries:
        command=shlex.split(entry['command'])
        if '-o' in command:
            indexed[(Path(entry['directory'])/command[command.index('-o')+1]).resolve()]=(entry,command)
    for k,arg in enumerate(args):
        if arg.startswith('-') or not arg.endswith('.o') or arg in excluded:continue
        original=(cwd/arg).resolve()
        if original.exists():continue
        entry,command=indexed[original]
        target=folder/('restored-'+str(len(commands))+'.o')
        command=list(command);command[command.index('-o')+1]=str(target)
        sources[entry['file']]=digest(entry['file'])
        commands.append((command,entry['directory']))
        result[k]=str(target)
    return result,commands,sources


def build():
    cwd=OLD/'cmake-cache'
    entries=json.loads((cwd/'compile_commands.json').read_text())
    entry=next(e for e in entries if e['file']==str(SOURCE))
    line=subprocess.check_output(['ninja','-C',str(cwd),'-t','commands','libnetwork'],text=True).splitlines()[-1]
    original=OLD/'source/build/lib/libns3.36.1-network-debug.so'
    before=digest(original)
    identity=hashlib.sha256((digest(__file__)+digest(SOURCE)+digest(Path(__file__).with_name('queue_fix.py'))+
                             before+line+entry['command']).encode()).hexdigest()[:16]
    folder=ROOT/'.tools'/('queue-initialized-'+identity)
    library=folder/original.name;manifest=folder/'manifest.json'
    if folder.exists():
        state=json.loads(manifest.read_text())
        if state['status']!='verified' or digest(library)!=state['library_sha256']:
            raise ValueError('existing build not verified; no automatic retry')
        return library
    folder.mkdir(parents=True,exist_ok=False)
    source=prepared_source(folder,rename_for_test=False);obj=folder/'queue.o'
    compile=shlex.split(entry['command'])
    compile[compile.index(str(SOURCE))]=str(source)
    compile[compile.index('-o')+1]=str(obj)
    compile+=['-I'+str(SOURCE.parent)]
    link=link_command(line,obj,library)
    link,restored,sources=restore_objects(link,cwd,entries,folder,(str(obj),))
    generated=[command[command.index('-o')+1] for command,_ in restored]
    inputs=link_inputs(link,cwd,(str(obj),str(library),*generated))
    state=dict(status='building',original=str(original),original_sha256=before,
        source_sha256=digest(SOURCE),patched_source_sha256=digest(source),
        compile=compile,link=link,inputs=inputs,library=str(library),
        restored_objects=restored,restored_sources=sources)
    def save():manifest.write_text(json.dumps(state,indent=2)+'\n')
    save()
    try:
        def compile_restored(item):
            index,(command,directory)=item
            with (folder/f'restored-{index}.log').open('x') as stream:
                subprocess.run(command,cwd=directory,check=True,timeout=120,
                               stdout=stream,stderr=subprocess.STDOUT)
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(compile_restored,enumerate(restored)))
        for name,command in [('compile',compile),('link',link)]:
            with (folder/f'{name}.log').open('x') as stream:
                subprocess.run(command,cwd=cwd,check=True,timeout=120,stdout=stream,stderr=subprocess.STDOUT)
        # Link the normal test to the ORIGINAL SONAME, then load ONLY the isolated
        # library via a child-specific environment. No test-only type rename.
        test=folder/'queue-test';libs=original.parent
        command=['g++','-std=c++17','-DNS3_ASSERT_ENABLE','-DNS3_LOG_ENABLE','-DNS3_MTP',
            '-I'+str(OLD/'source/build/include'),str(Path(__file__).with_name('queue_initialization_test.cc')),
            '-L'+str(libs),'-Wl,-rpath,'+str(libs),'-lns3.36.1-network-debug',
            '-lns3.36.1-core-debug','-o',str(test)]
        subprocess.run(command,check=True,capture_output=True,text=True,timeout=60)
        env=dict(os.environ,LD_LIBRARY_PATH=str(folder)+':'+str(libs))
        resolved=subprocess.check_output(['ldd',str(test)],env=env,text=True)
        if str(library) not in resolved:raise ValueError('loader did not select isolated library')
        checked=subprocess.run([str(test)],env=env,check=True,capture_output=True,text=True,timeout=5)
        if digest(original)!=before:raise ValueError('original library changed')
        if any(digest(p)!=sha for p,sha in inputs.items()):raise ValueError('original build inputs changed')
        if any(digest(p)!=sha for p,sha in sources.items()):raise ValueError('original sources changed')
        state.update(status='verified',library_sha256=digest(library),loader=resolved,
                     test_stdout=checked.stdout,test_command=command)
    except BaseException as exc:
        state.update(status='failed',error=repr(exc));raise
    finally:save()
    return library


if __name__=='__main__':print(build())
