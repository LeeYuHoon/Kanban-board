"""Offline real Gradle validation in a temporary project, no dependency download."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--distribution');args=parser.parse_args()
    candidates=sorted((Path.home()/'.gradle/wrapper/dists').glob('gradle-*-bin/*/gradle-*/bin/gradle'))
    distribution=Path(args.distribution) if args.distribution else candidates[-1].parent.parent if candidates else None
    if not distribution:raise ValueError('An existing offline Gradle distribution is required.')
    java=subprocess.check_output(['/usr/libexec/java_home'],text=True).strip()
    worker=Path(__file__).resolve().parents[1]/'kanban/validation_worker.py'
    report={'actual_gradle':str(distribution),'backend':'docker-network-none','network_downloads':False,'runs':[]}
    with tempfile.TemporaryDirectory(prefix='kanban-real-gradle-') as temp:
        root=Path(temp);project=root/'project';project.mkdir()
        # A reviewed runtime is copied into the allowed test workspace; no home
        # cache or user init scripts are exposed to the sandbox.
        runtime=project/'.gradle-runtime';shutil.copytree(distribution,runtime)
        (project/'settings.gradle').write_text("rootProject.name='offline-fixture'\n")
        (project/'build.gradle').write_text("tasks.register('checkFixture') { doLast { assert !new File('/Users').exists(); assert System.getenv('KANBAN_FIXTURE_SECRET') == null; def denied=false; try { def s=new java.net.Socket(); s.connect(new java.net.InetSocketAddress('1.1.1.1',53),500); s.close() } catch(java.io.IOException expected) { denied=true }; assert denied; assert file('answer.txt').text.trim() == '42' } }\n")
        env=dict(os.environ,KANBAN_FIXTURE_SECRET='must-not-enter-container',JAVA_HOME=java,PATH=str(runtime/'bin')+':'+os.environ.get('PATH',''))
        for value in ('0','42'):
            (project/'answer.txt').write_text(value+'\n')
            result=subprocess.run([sys.executable,str(worker),json.dumps(['gradle','checkFixture','-Dorg.gradle.jvmargs='])],cwd=project,env=env,capture_output=True,text=True,timeout=180)
            report['runs'].append(dict(value=value,exit_code=result.returncode,output=result.stdout[-12000:],error=result.stderr[-2000:]))
        with (project/'build.gradle').open('a') as target:
            target.write("tasks.register('waitFixture') { doLast { println 'WAIT_FIXTURE_STARTED'; Thread.sleep(60000) } }\n")
        docker=shutil.which('docker')
        def containers():return set(subprocess.check_output([docker,'ps','-aq','--filter','name=kanban-gradle-'],text=True).split())
        before=containers()
        with (root/'cancel-output.txt').open('w+') as output:
            process=subprocess.Popen([sys.executable,str(worker),json.dumps(['gradle','waitFixture'])],cwd=project,env=env,stdout=output,stderr=output,start_new_session=True)
            started=False;deadline=time.monotonic()+60
            try:
                while process.poll() is None and time.monotonic()<deadline:
                    output.flush();output.seek(0)
                    if 'WAIT_FIXTURE_STARTED' in output.read():started=True;break
                    time.sleep(.2)
            finally:
                if process.poll() is None:process.terminate()
                process.wait(timeout=10)
            report['cancellation']=dict(task_started=started,container_removed=not (containers()-before))
    report['passed']=report['runs'][0]['exit_code']!=0 and report['runs'][1]['exit_code']==0 and all(report['cancellation'].values())
    output=Path(__file__).resolve().parents[1]/'.local/real-gradle-check.json';output.write_text(json.dumps(report,indent=2));print(json.dumps(dict(passed=report['passed'],codes=[r['exit_code'] for r in report['runs']])),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
