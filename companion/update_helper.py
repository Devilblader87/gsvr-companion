"""Detached, offline update worker. Frozen separately so no installed DLL stays loaded."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import updater
import update_processes


def run(job, wait=update_processes.wait, spawn=updater.spawn_detached, apply=updater.apply):
    root = job['root']
    status = {'ok': False}
    try:
        if not wait(job['pids'], job.get('timeout', 600)):
            raise updater.UpdateError('Timed out waiting for GSVR to exit')
        deadline = time.monotonic() + job.get('lock_timeout', 60)
        while True:
            try:
                apply(job['stage'], root, job['kind'], job['files'])
                break
            except updater.FilesLocked:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.5)
        status['ok'] = True
    except Exception as e:
        status['error'] = str(e)
    finally:
        with open(os.path.join(root, '.gsvr-update-result.json'), 'w', encoding='utf-8') as f:
            json.dump(status, f)
        os.remove(os.path.join(root, updater.STAGING, 'pending'))
    # On timeout an old GUI may still be open. Do not start a duplicate.
    if status['ok'] or wait(job['pids'], 0):
        spawn(job['argv'], cwd=root)
    return 0 if status['ok'] else 1


def main():
    with open(sys.argv[1], encoding='utf-8') as f:
        job = json.load(f)
    with open(sys.argv[1] + '.ready', 'w') as f:
        f.write('ready')
    return run(job)


if __name__ == '__main__':
    sys.exit(main())
