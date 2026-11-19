"""Reject large/new raw artifacts or recognizable credentials in a Git index."""
import argparse
import json
from pathlib import Path
import re
import subprocess

SECRET = re.compile(rb'(?:gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)')


def audit(root,max_bytes=8_000_000,all_tracked=False):
    root=Path(root).resolve()
    run=lambda *args:subprocess.check_output(['git','-C',str(root),*args])
    raw = run('ls-files','-z') if all_tracked else run('diff','--cached','--name-only','--diff-filter=ACMR','-z')
    paths=[p for p in raw.decode().split('\0') if p]
    findings=[];total=0
    for name in paths:
        blob=run('show',':'+name);total+=len(blob)
        if len(blob)>max_bytes:findings.append({'path':name,'reason':'oversized','bytes':len(blob)})
        if SECRET.search(blob):findings.append({'path':name,'reason':'possible credential'})
        components=set(Path(name).parts)
        if components.intersection({'.venv','sessions','downloads','cache','raw','source','matches','runtime'}):
            findings.append({'path':name,'reason':'raw/cache/runtime directory'})
        if name.endswith(('.joblib','.pkl','.parquet','.crdownload')):
            findings.append({'path':name,'reason':'local binary/data artifact'})
        if name.endswith('.json'):
            try:value=json.loads(blob)
            except (ValueError,UnicodeDecodeError):continue
            # Definitions in source are allowed; an exported numeric account key is not.
            if re.search(rb'"(?:account_id|steam_id|accountId)"\s*:\s*\d+',blob):
                findings.append({'path':name,'reason':'raw personal account identifier'})
    return {'repository':str(root),'scope':'entire Git index' if all_tracked else 'staged changes',
            'staged_files':len(paths),'staged_bytes':total,
            'max_new_file_bytes':max_bytes,'findings':findings,'passed':not findings}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('repository',nargs='?',default='.')
    p.add_argument('--output');p.add_argument('--all-tracked',action='store_true')
    args=p.parse_args();result=audit(args.repository,all_tracked=args.all_tracked)
    rendered=json.dumps(result,indent=2)
    if args.output:Path(args.output).write_text(rendered,encoding='utf-8')
    print(rendered)
    raise SystemExit(0 if result['passed'] else 1)
